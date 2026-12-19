"""Who is waiting for what, in this process.

A target holds one request open for its responses; a client holds one stream
open for its person's events. Both wait here, and are woken the moment there
is something for them. Nothing here is stored: the database is the record,
and a woken waiter reads it.
"""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from typing import Any

from .models import EVENTS


class Hub:
    def __init__(self) -> None:
        self._targets: dict[str, set[asyncio.Event]] = defaultdict(set)
        self._streams: dict[int, set[asyncio.Queue[str]]] = defaultdict(set)

    # -- targets waiting for responses -----------------------------------------------

    async def wait_for_target(self, target_id: str, seconds: float) -> None:
        event = asyncio.Event()
        self._targets[target_id].add(event)
        try:
            await asyncio.wait_for(event.wait(), timeout=seconds)
        except TimeoutError:
            pass
        finally:
            self._targets[target_id].discard(event)

    def wake_target(self, target_id: str) -> None:
        for event in list(self._targets.get(target_id, ())):
            event.set()

    # -- clients streaming a person's events -------------------------------------

    def subscribe(self, person_id: int) -> asyncio.Queue[str]:
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=1000)
        self._streams[person_id].add(queue)
        return queue

    def unsubscribe(self, person_id: int, queue: asyncio.Queue[str]) -> None:
        self._streams[person_id].discard(queue)

    def publish(self, person_id: int, event: str, data: dict[str, Any]) -> None:
        """One Server-Sent Event to every stream the person has open. A stream
        too far behind loses the event; it will be told to read again.

        The data is checked against the event's model first: an event whose
        shape has drifted from what is described fails here, not in a client."""
        checked = EVENTS[event].model_validate(data).model_dump(mode='json')
        message = f'event: {event}\ndata: {json.dumps(checked, ensure_ascii=False)}\n\n'
        for queue in list(self._streams.get(person_id, ())):
            try:
                queue.put_nowait(message)
            except asyncio.QueueFull:
                pass
