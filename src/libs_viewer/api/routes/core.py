'''Instrument-agnostic /api/core/... routes (status and background jobs).'''

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any, TypeVar

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse

from ... import __version__
from ...core.jobs import TERMINAL_STATES, JobExpired, JobInfo, JobRunner
from ...core.paths import data_dir, nist_cache_dir, nist_db_path
from ...core.tools import MCP_MAX_TIER, ToolNamespace, ToolTier
from ..schemas import (
    CoreStatusResponse,
    JobListResponse,
    JobStatusResponse,
    PathsInfo,
    ToolListResponse,
    ToolSchemaInfo,
)

router = APIRouter(prefix='/core', tags=['core'])

_T = TypeVar('_T')


def _job_lookup(fn: Callable[[str], _T], job_id: str) -> _T:
    '''Call a JobRunner method for `job_id`, mapping its KeyErrors to 404 / 410 explicitly.'''
    try:
        return fn(job_id)
    except JobExpired:
        raise HTTPException(status.HTTP_410_GONE, f'Job expired from history: {job_id}') from None
    except KeyError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f'Not found: {job_id}') from None


def _json_safe(value: Any) -> tuple[Any, str | None]:
    '''(value, None) if it survives strict JSON, else (None, reason). Jobs should return small
    JSON handles; if one returns an ndarray / object / NaN we still report the job's state.'''
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError) as exc:
        return None, f'result is not JSON-serialisable ({type(exc).__name__}: {exc})'
    return value, None


def _job_response(info: JobInfo, runner: JobRunner, *, include_result: bool = True) -> JobStatusResponse:
    data: dict[str, Any] = info.to_dict()
    if include_result and info.state == 'succeeded':
        try:
            data['result'], data['result_error'] = _json_safe(runner.result(info.job_id))
        except (KeyError, RuntimeError):
            data['result'] = None
    return JobStatusResponse(**data)


@router.get('/status', response_model=CoreStatusResponse)
def core_status(request: Request) -> CoreStatusResponse:
    '''App version, per-user data paths, and active SessionStore memory stats.'''
    db_path = request.app.state.db_path or nist_db_path()
    cache_dir = request.app.state.cache_dir or nist_cache_dir()
    return CoreStatusResponse(
        version=__version__,
        paths=PathsInfo(
            data_dir=str(data_dir()),
            nist_db=str(db_path),
            nist_cache=str(cache_dir),
        ),
        session=request.app.state.store.stats(),
    )


@router.get('/jobs', response_model=JobListResponse)
def list_jobs(request: Request) -> JobListResponse:
    '''List all tracked background jobs in submission order.'''
    runner: JobRunner = request.app.state.runner
    return JobListResponse(
        jobs=[_job_response(info, runner, include_result=False) for info in runner.list_jobs()]
    )


@router.get('/jobs/{job_id}', response_model=JobStatusResponse)
def get_job(job_id: str, request: Request) -> JobStatusResponse:
    '''Status snapshot (and lightweight result handle once succeeded) for one job.'''
    runner: JobRunner = request.app.state.runner
    return _job_response(_job_lookup(runner.status, job_id), runner, include_result=True)


@router.get('/jobs/{job_id}/events')
def stream_job_events(job_id: str, request: Request) -> StreamingResponse:
    '''
    Stream job progress updates as NDJSON (`application/x-ndjson`, one JSON object per line)
    until the job reaches a terminal state (`succeeded`, `failed`, or `cancelled`).

    Consumed via `fetch()` with `X-Session-Token` (never EventSource / query tokens).
    '''
    runner: JobRunner = request.app.state.runner
    # Validate existence up front so unknown/expired IDs return 404/410 before streaming starts.
    first = _job_lookup(runner.status, job_id)

    def _generate() -> Iterator[bytes]:
        snap = first
        yield (
            json.dumps(
                _job_response(snap, runner, include_result=snap.state == 'succeeded').model_dump(),
                allow_nan=False,
            ) + '\n'
        ).encode('utf-8')

        while snap.state not in TERMINAL_STATES:
            try:
                nxt = runner.wait_for_update(job_id, after_seq=snap.seq, timeout=1.0)
            except KeyError:        # JobExpired included: trimmed from history mid-stream
                break
            if nxt.seq == snap.seq and nxt.state not in TERMINAL_STATES:
                continue
            snap = nxt
            yield (
                json.dumps(
                    _job_response(snap, runner, include_result=snap.state == 'succeeded').model_dump(),
                    allow_nan=False,
                ) + '\n'
            ).encode('utf-8')

    return StreamingResponse(
        _generate(),
        media_type='application/x-ndjson',
        headers={'Cache-Control': 'no-cache'},
    )


@router.delete('/jobs/{job_id}', response_model=JobStatusResponse)
def cancel_job(job_id: str, request: Request) -> JobStatusResponse:
    '''Request cooperative cancellation of a queued or running background job.'''
    runner: JobRunner = request.app.state.runner
    _job_lookup(runner.cancel, job_id)
    return _job_response(_job_lookup(runner.status, job_id), runner, include_result=False)


@router.get('/tools', response_model=ToolListResponse)
def list_tools(
    request: Request,
    mcp_only: bool = Query(default=False, description='True = Tiers 0-2 only (hides Tier 3)'),
    namespace: ToolNamespace | None = Query(default=None, description='Filter by namespace'),
) -> ToolListResponse:
    '''List registered tool schemas (useful for UI/debugging and inspecting the MCP surface).'''
    max_tier = MCP_MAX_TIER if mcp_only else ToolTier.USER_ONLY
    schemas = request.app.state.tools.schemas(max_tier=max_tier, namespace=namespace)
    return ToolListResponse(tools=[ToolSchemaInfo(**s) for s in schemas])
