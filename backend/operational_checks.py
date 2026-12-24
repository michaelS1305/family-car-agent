"""Read-only operations checks. No credentials or individual activity in output."""
import hmac
import os
import re
import time

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from environment import EnvironmentUnavailable, resolve_environment

router = APIRouter(include_in_schema=False)
_recent = {}
_paths = ('take', 'return', 'reservation', 'chat')


def observed(name, success=True):
    if name in _paths or name == 'pool':
        _recent[name] = (time.monotonic(), success)


def transition(result):
    if getattr(result, 'kind', None) == 'accepted' and getattr(result, 'admission_outcome', None) == 'accepted':
        path = {'opened': 'take', 'returned': 'return'}.get(result.transition)
        if path:
            observed(path)


def snapshot():
    now = time.monotonic()
    last, committed = _recent.get('pool', (None, False))
    ready = None if last is None else bool(committed and now-last <= 105)
    return {'v': 1, 'db': ready, 'evidence': {
        name: True if name in _recent and now-_recent[name][0] <= 300 else None
        for name in _paths}}


@router.get('/internal/v1/readiness')
async def readiness(request: Request):
    headers = {'Cache-Control':'private, no-store'}
    try:
        env = resolve_environment()
    except EnvironmentUnavailable:
        return Response(status_code=403, headers=headers)
    key_name = {'production': 'FCA_READINESS_KEY',
                'development': 'FCA_READINESS_KEY_DEVELOPMENT'}.get(env)
    key = os.getenv(key_name, '') if key_name else ''
    if (request.url.scheme != 'https' or request.url.query or
            not re.fullmatch(r'[A-Za-z0-9_-]{43,128}', key) or
            len(request.headers.getlist('authorization')) != 1 or
            not hmac.compare_digest(request.headers['authorization'].encode(), ('Bearer '+key).encode())):
        return Response(status_code=403, headers=headers)
    return JSONResponse(snapshot(), headers=headers)
