"""Notifications to a device: which ones a person's browsers and apps get."""

# No `from __future__ import annotations` here: FastAPI reads these functions'
# parameter types at run time, and several name things local to `add`.
from typing import Annotated, Any

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request

from ..callers import public_base
from ..models import ApnsDeviceIn, ApnsDeviceRemoveIn, PushKey, PushSubscribed, PushSubscribeIn, PushUnsubscribeIn
from ..push import is_push_service
from ..store import Key
from .server import Server


def add(app: FastAPI, server: Server) -> None:
    store = server.store
    push = server.push
    seeing = server.seeing

    @app.get('/v1/push/key', response_model=PushKey)
    def push_key(key: Annotated[Key, Depends(seeing)]) -> dict[str, Any]:
        return {'publicKey': push.public_key()}

    @app.put('/v1/push/subscription', response_model=PushSubscribed)
    def push_subscribe(body: PushSubscribeIn, request: Request,
                       key: Annotated[Key, Depends(seeing)]) -> dict[str, Any]:
        if not is_push_service(body.endpoint):
            raise HTTPException(400, 'that is not the address of a browser push service')
        notify_at = store.subscribe(key, body.endpoint, body.keys.p256dh, body.keys.auth, body.showText,
                                    public_base(request), body.notifyAt)
        return {'subscribed': True, 'showText': body.showText, 'notifyAt': notify_at}

    @app.put('/v1/push/apns', response_model=PushSubscribed)
    def apns_register(body: ApnsDeviceIn, key: Annotated[Key, Depends(seeing)],
                      background: BackgroundTasks) -> dict[str, Any]:
        """A native app registering its device token with Apple's push service."""
        if push.apns is None:
            raise HTTPException(404, 'this server sends no native notifications: it has no Apple push key')
        notify_at = store.add_apns_device(key, body.deviceToken, body.environment, body.showText, body.notifyAt)
        badge = store.set_apns_badge(body.deviceToken, body.badge)
        background.add_task(push.update_badges, [key.person_id])
        return {'subscribed': True, 'showText': body.showText, 'notifyAt': notify_at, 'badge': badge}

    @app.post('/v1/push/apns/remove', response_model=PushSubscribed)
    def apns_remove(body: ApnsDeviceRemoveIn, key: Annotated[Key, Depends(seeing)]) -> dict[str, Any]:
        store.remove_apns_device(key.person_id, body.deviceToken)
        return {'subscribed': False, 'showText': False}

    @app.post('/v1/push/unsubscribe', response_model=PushSubscribed)
    def push_unsubscribe(body: PushUnsubscribeIn, key: Annotated[Key, Depends(seeing)]) -> dict[str, Any]:
        store.unsubscribe(key.person_id, body.endpoint)
        return {'subscribed': False, 'showText': False}
