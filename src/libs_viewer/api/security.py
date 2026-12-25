'''Loopback security guards for the local internal FastAPI server (Chunk 2.3).

Three mandatory guards (see docs/plan/PLAN_API_TS_ASD.md §1):
  1. Required per-launch `X-Session-Token` header on every `/api/*` route
     (constant-time comparison; never accepted in URL query strings).
  2. Strict `Host` header check rejecting any request whose Host is not in the
     exact bound host set (`127.0.0.1:<port>` / `localhost:<port>`), blocking
     DNS-rebinding attacks from other open browser tabs.
  3. No CORS middleware / no `Access-Control-Allow-Origin` headers.
'''

from __future__ import annotations

import json
import secrets
from collections.abc import Iterable

from fastapi import HTTPException, Request, Security, status
from fastapi.security import APIKeyHeader

SESSION_TOKEN_HEADER = 'X-Session-Token'

# Declares the header in the OpenAPI schema (the Authorize button in /docs). auto_error=False
# leaves the check, and the 401, to require_session_token.
_session_token_scheme = APIKeyHeader(
    name=SESSION_TOKEN_HEADER, scheme_name='SessionToken', auto_error=False)


def generate_session_token() -> str:
    '''Generate a high-entropy per-launch session token.'''
    return secrets.token_urlsafe(32)


def loopback_hosts(port: int) -> frozenset[str]:
    '''Exact allowed Host header values for a server bound to `127.0.0.1:<port>`.'''
    if isinstance(port, bool) or not (1 <= port <= 65535):
        raise ValueError(f'port must be 1..65535, got {port!r}')
    return frozenset({f'127.0.0.1:{port}', f'localhost:{port}'})


class StrictHostMiddleware:
    '''Pure ASGI middleware rejecting requests whose Host header is not explicitly allowed.'''

    def __init__(self, app, allowed_hosts: Iterable[str]) -> None:
        normalized = frozenset(h.strip().lower() for h in allowed_hosts if h and h.strip())
        if not normalized or '*' in normalized:
            raise ValueError('allowed_hosts must be a non-empty set of explicit host[:port] values')
        self.app = app
        self.allowed_hosts = normalized

    async def __call__(self, scope, receive, send) -> None:
        if scope['type'] in ('http', 'websocket'):
            host = ''
            for key, value in scope.get('headers', ()):
                if key.lower() == b'host':
                    host = value.decode('latin-1').strip().lower()
                    break
            if host not in self.allowed_hosts:
                if scope['type'] == 'websocket':
                    await send({'type': 'websocket.close', 'code': 1008})
                    return
                body = json.dumps({'detail': 'Invalid Host header'}).encode('utf-8')
                await send({
                    'type': 'http.response.start',
                    'status': status.HTTP_403_FORBIDDEN,
                    'headers': [
                        (b'content-type', b'application/json'),
                        (b'content-length', str(len(body)).encode('ascii')),
                    ],
                })
                await send({'type': 'http.response.body', 'body': body})
                return
        await self.app(scope, receive, send)


def require_session_token(
    request: Request,
    provided: str | None = Security(_session_token_scheme),
) -> None:
    '''FastAPI dependency enforcing the per-launch `X-Session-Token` header.'''
    expected: str = request.app.state.session_token
    # Compare bytes: compare_digest(str, str) raises TypeError on non-ASCII input (a 500, not a 401).
    if not provided or not secrets.compare_digest(provided.encode('utf-8'),
                                                  expected.encode('utf-8')):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f'Missing or invalid {SESSION_TOKEN_HEADER}',
        )
