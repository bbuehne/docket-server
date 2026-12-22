"""A person's keys, and the key each of their devices signs answers with."""

# No `from __future__ import annotations` here: FastAPI reads these functions'
# parameter types at run time, and several name things local to `add`.
import secrets
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException

from ..models import KeyIssued, KeyNewIn, KeyRevoked, Keys, SigningKey, SigningKeyIn
from ..signing import fingerprint_of, public_key_of
from ..store import Key
from .server import Server


def add(app: FastAPI, server: Server) -> None:
    store = server.store
    answering = server.answering
    managing = server.managing

    def key_view(row: Any, current: Key) -> dict[str, Any]:
        return {
            'id': row['id'], 'label': row['label'], 'kind': row['kind'],
            'scopes': [scope for scope in row['scopes'].split(',') if scope],
            'createdAt': row['created_at'], 'lastUsedAt': row['last_used_at'], 'expiresAt': row['expires_at'],
            'revokedAt': row['revoked_at'], 'isThisKey': row['id'] == current.id,
        }

    @app.get('/v1/keys', response_model=Keys)
    def list_keys(key: Annotated[Key, Depends(managing)]) -> dict[str, Any]:
        return {'keys': [key_view(row, key) for row in store.keys_of(key.person_id)]}

    @app.post('/v1/keys', response_model=KeyIssued)
    def issue_key(body: KeyNewIn, key: Annotated[Key, Depends(managing)]) -> dict[str, Any]:
        scopes = set(body.scopes)
        if body.kind == 'session' and scopes:
            raise HTTPException(400, 'a session key has no scopes: it publishes its own sessions and takes their answers')
        if body.kind == 'client' and 'see' not in scopes:
            raise HTTPException(400, 'a client key needs see, or see and answer')
        secret = ('dks_' if body.kind == 'session' else 'dkc_') + secrets.token_urlsafe(32)
        expires_at = None if body.expiresInDays is None else store.now() + body.expiresInDays * 86400
        key_id = store.add_key(key.person_id, body.label, body.kind, scopes, secret, expires_at=expires_at)
        store.audit('key.issue', person_id=key.person_id, key_id=key.id, detail={'issued': key_id})
        return {'key': secret, 'issued': key_view(store.key_row(key_id), key)}

    @app.post('/v1/keys/{key_id}/revoke', response_model=KeyRevoked)
    def revoke(key_id: int, key: Annotated[Key, Depends(managing)]) -> dict[str, Any]:
        row = store.key_row(key_id)
        # Someone else's key answers as missing: a key learns nothing of others'.
        if row is None or row['person_id'] != key.person_id:
            raise HTTPException(404, 'no such key')
        if row['revoked_at'] is not None:
            return {'revoked': True}
        store.revoke_key(key_id)
        if store.signing_key(key_id) is not None:
            server.devices_changed(key.person_id)
        return {'revoked': True}

    @app.get('/v1/signing-key', response_model=SigningKey)
    def get_signing_key(key: Annotated[Key, Depends(answering)]) -> dict[str, Any]:
        registered = store.signing_key(key.id)
        return {'fingerprint': None if registered is None else registered['fingerprint']}

    @app.put('/v1/signing-key', response_model=SigningKey)
    def put_signing_key(body: SigningKeyIn, key: Annotated[Key, Depends(answering)]) -> dict[str, Any]:
        try:
            public_key_of(body.publicKey)
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        fingerprint = fingerprint_of(body.publicKey)
        store.set_signing_key(key, body.publicKey, fingerprint)
        server.devices_changed(key.person_id)
        return {'fingerprint': fingerprint}
