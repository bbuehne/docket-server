"""Signing a machine or an app in by device code: it shows a code, and its person
approves it in a browser."""

# No `from __future__ import annotations` here: FastAPI reads these functions'
# parameter types at run time, and several name things local to `add`.
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Request

from ..callers import public_base
from ..models import (
    DeviceDecided, DeviceDecideIn, DeviceRequest, DeviceStarted, DeviceStartIn, DeviceToken, DeviceTokenIn,
)
from ..store import Key
from .server import Server

#: How long a device code waits for its person, and how often to poll.
DEVICE_LIFETIME = 600

DEVICE_INTERVAL = 5


def add(app: FastAPI, server: Server) -> None:
    store = server.store
    knock = server.knock
    answering = server.answering

    @app.post('/v1/device', response_model=DeviceStarted)
    def device_start(body: DeviceStartIn, request: Request) -> dict[str, Any]:
        knock(request)
        scopes = set(body.scopes)
        if body.kind == 'session' and scopes:
            raise HTTPException(400, 'a session key has no scopes: it publishes its own sessions and takes their answers')
        if body.kind == 'client' and 'see' not in scopes:
            raise HTTPException(400, 'a client key needs see, or see and answer')
        device_code, user_code = store.start_device(body.label, DEVICE_LIFETIME, body.kind, scopes)
        return {'deviceCode': device_code, 'userCode': user_code,
                'verificationUri': f'{public_base(request)}/docket/connect',
                'expiresIn': DEVICE_LIFETIME, 'interval': DEVICE_INTERVAL}

    @app.post('/v1/device/token', response_model=DeviceToken)
    def device_token(body: DeviceTokenIn, request: Request) -> dict[str, Any]:
        knock(request)
        status, secret = store.take_device_key(body.deviceCode)
        return {'status': status, 'key': secret}

    @app.get('/v1/device/{user_code}', response_model=DeviceRequest)
    def device_request(user_code: str, key: Annotated[Key, Depends(answering)]) -> dict[str, Any]:
        row = store.device_by_user_code(user_code)
        if row is None:
            raise HTTPException(404, 'no such code waiting: it may have expired, or been used')
        return {'userCode': row['user_code'], 'label': row['label'], 'kind': row['kind'] or 'session',
                'scopes': sorted(scope for scope in (row['scopes'] or '').split(',') if scope),
                'expiresAt': row['expires_at']}

    @app.post('/v1/device/decide', response_model=DeviceDecided)
    def device_decide(body: DeviceDecideIn, key: Annotated[Key, Depends(answering)]) -> dict[str, Any]:
        if store.decide_device(body.userCode, key.person_id, body.approve) is None:
            raise HTTPException(404, 'no such code waiting: it may have expired, or been used')
        return {'approved': body.approve}
