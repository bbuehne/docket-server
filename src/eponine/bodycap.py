"""A limit on how large a request may be."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from fastapi.responses import JSONResponse


class BodyCap:
    """Refuses a request larger than `limit`: at once when it says so, else
    as soon as it has sent that much. It comes before anything reads the
    request, so before its key is checked: anyone can send one."""

    def __init__(self, app: Any, limit: int) -> None:
        self.app = app
        self.limit = limit

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope['type'] != 'http':
            await self.app(scope, receive, send)
            return
        length = dict(scope['headers']).get(b'content-length', b'')
        if length.isdigit() and int(length) > self.limit:
            await JSONResponse({'detail': 'request too large'}, status_code=413)(scope, receive, send)
            return
        read = 0

        async def counted() -> Any:
            nonlocal read
            message = await receive()
            read += len(message.get('body', b''))
            if read > self.limit:
                raise HTTPException(413, 'request too large')
            return message

        await self.app(scope, counted, send)
