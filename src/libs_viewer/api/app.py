'''FastAPI application factory for the local LIBS Viewer backend (Chunks 2.3-2.4).'''

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pandas import errors as pd_errors

from .. import __version__
from ..core.jobs import JobExpired, JobRunner
from ..core.session import SessionStore
from ..core.session import store as default_store
from ..nist.query import NISTDatabaseMissing
from ..tools import build_tool_registry
from .cache import BaselineCache
from .routes import core as core_routes
from .routes import libs as libs_routes
from .routes import nist as nist_routes
from .security import StrictHostMiddleware, generate_session_token, loopback_hosts, require_session_token


def create_app(
    *,
    session_token: str | None = None,
    port: int | None = None,
    allowed_hosts: Iterable[str] | None = None,
    store: SessionStore | None = None,
    runner: JobRunner | None = None,
    db_path: str | Path | None = None,
    cache_dir: str | Path | None = None,
    expose_docs: bool = False,
    static_dir: str | Path | None = None,
) -> FastAPI:
    '''
    Build a locked-down local FastAPI application.

    Security defaults (see docs/plan/PLAN_API_TS_ASD.md §1):
      * Every `/api/*` route requires `X-Session-Token` (generated if omitted).
      * Every request must carry an explicitly allowed `Host` header (`127.0.0.1:<port>`
        and `localhost:<port>`, or `allowed_hosts` for tests).
      * No CORS middleware is installed.
      * Interactive OpenAPI docs routes (`/docs`, `/redoc`, `/openapi.json`) are disabled
        by default; `app.openapi()` still generates the full schema in Python.
    '''
    token = session_token if session_token is not None else generate_session_token()
    if not token:
        raise ValueError('session_token must be non-empty')

    if allowed_hosts is not None:
        hosts = frozenset(allowed_hosts)
    elif port is not None:
        hosts = loopback_hosts(port)
    else:
        hosts = loopback_hosts(8000)

    owns_runner = runner is None
    active_runner = JobRunner() if runner is None else runner
    active_store = default_store if store is None else store

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            if owns_runner:
                active_runner.shutdown(wait=True, cancel_pending=True)

    app = FastAPI(
        title='LIBS Viewer Local API',
        version=__version__,
        lifespan=lifespan,
        docs_url='/docs' if expose_docs else None,
        redoc_url='/redoc' if expose_docs else None,
        openapi_url='/openapi.json' if expose_docs else None,
    )

    app.state.session_token = token
    app.state.allowed_hosts = hosts
    app.state.store = active_store
    app.state.runner = active_runner
    app.state.db_path = Path(db_path) if db_path is not None else None
    app.state.cache_dir = Path(cache_dir) if cache_dir is not None else None
    app.state.nist_build_lock = threading.Lock()    # makes 'is a build running?' + submit atomic
    app.state.baseline_cache = BaselineCache()
    app.state.load_lock = threading.Lock()          # warnings.catch_warnings is not thread-safe
    app.state.tools = build_tool_registry(
        store=active_store,
        db_path=app.state.db_path,
        cache_dir=app.state.cache_dir,
    )

    # Strict Host guard (no CORS middleware is ever added).
    app.add_middleware(StrictHostMiddleware, allowed_hosts=hosts)

    # Domain-exception -> HTTP status mapping. Deliberately narrow: there are NO blanket
    # KeyError / ValueError handlers, because those would turn programming errors (and pydantic
    # ValidationErrors, which are ValueErrors) into 404 / 400 "client" errors. Routes raise
    # HTTPException for the cases they expect; anything else is a real 500.
    @app.exception_handler(NISTDatabaseMissing)
    async def _handle_nist_missing(_request: Request, exc: NISTDatabaseMissing) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={'detail': str(exc)},
        )

    @app.exception_handler(JobExpired)
    async def _handle_job_expired(_request: Request, exc: JobExpired) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_410_GONE,
            content={'detail': f'Job expired from history: {exc}'},
        )

    # sqlite3 errors, and pandas' wrapper around them (read_sql_query raises its own
    # DatabaseError), both mean "the database file is not usable".
    async def _handle_unreadable_database(_request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={'detail': f'Database unreadable ({type(exc).__name__}: {exc}); rebuild it.'},
        )

    for db_error in (sqlite3.DatabaseError, pd_errors.DatabaseError):
        app.add_exception_handler(db_error, _handle_unreadable_database)

    api = APIRouter(prefix='/api', dependencies=[Depends(require_session_token)])
    api.include_router(core_routes.router)
    api.include_router(nist_routes.router)
    api.include_router(libs_routes.router)
    app.include_router(api)

    # Optional bundled frontend (Chunk 3.4 desktop app): serve built Vite assets from the same
    # loopback origin. Never injects the session token into HTML — pywebview hands the token
    # directly to the native window via `window.pywebview.api.get_session_token()`.
    if static_dir is not None:
        static_root = Path(static_dir).resolve()
        index_html = static_root / 'index.html'
        if not index_html.is_file():
            raise FileNotFoundError(
                f'Frontend build not found at {index_html}. Run `python scripts/build_frontend.py`.'
            )
        assets_dir = static_root / 'assets'
        if assets_dir.is_dir():
            app.mount('/assets', StaticFiles(directory=assets_dir), name='frontend-assets')

        @app.get('/', include_in_schema=False)
        def _serve_index() -> FileResponse:
            return FileResponse(index_html)

        @app.get('/{asset_path:path}', include_in_schema=False)
        def _serve_static_file(asset_path: str) -> FileResponse:
            if asset_path == 'api' or asset_path.startswith('api/'):
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Not found')
            candidate = (static_root / asset_path).resolve()
            if candidate.is_relative_to(static_root) and candidate.is_file():
                return FileResponse(candidate)
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Not found')

    return app
