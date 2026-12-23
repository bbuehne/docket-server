"""Who is waiting for what, in this process.

A target holds one request open for its responses; a client holds one stream
open for its person's events. Both wait here, and are woken the moment there
is something for them. Nothing here is stored: the database is the record,
and a woken waiter reads it.

Those who wait do so on the server's event loop; those who wake them are
mostly in worker threads, where calls are handled. What a waiter waits on may
be touched only from its own loop, so a waker hands the loop the touch to make.
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from typing import Any

from .models import EVENTS


#: Whose streams: a person's, for their docket, or those of their keys that
#: read issue lists. Kept apart, so nothing of the one can reach the other.
type Audience = int | tuple[str, int]


def lists_of(person_id: int) -> Audience:
    return ('lists', person_id)


def as_sent(event: str, data: dict[str, Any]) -> str:
    """An event as the stream carries it. Its data is checked against the
    event's model first: one whose shape has drifted from what is described
    fails here, not in a client."""
    checked = EVENTS[event].model_validate(data).model_dump(mode='json')
    return f'event: {event}\ndata: {json.dumps(checked, ensure_ascii=False)}\n\n'


class Hub:
    #: How many events wait for a stream that reads slowly, or not at all.
    BACKLOG = 1000

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._targets: dict[str, set[tuple[asyncio.AbstractEventLoop, asyncio.Event]]] = {}
        self._streams: dict[Audience, set[tuple[asyncio.AbstractEventLoop, asyncio.Queue[str | None]]]] = {}

    def _add(self, where: dict[Any, set[Any]], who: Any, waiter: Any) -> None:
        with self._lock:
            where.setdefault(who, set()).add(waiter)

    def _discard(self, where: dict[Any, set[Any]], who: Any, waiter: Any) -> None:
        with self._lock:
            waiters = where.get(who, set())
            waiters.discard(waiter)
            if not waiters:
                where.pop(who, None)

    def _tell(self, where: dict[Any, set[Any]], who: Any, touch: Callable[[Any], None]) -> None:
        with self._lock:
            waiters = list(where.get(who, ()))
        for loop, waiter in waiters:
            try:
                loop.call_soon_threadsafe(touch, waiter)
            except RuntimeError:
                pass  # Its loop has closed: nobody waits there any more.

    # -- targets waiting for responses -----------------------------------------------

    @contextmanager
    def listening(self, target_id: str) -> Iterator[Callable[[float], Awaitable[None]]]:
        """Listens for a target from now on, and gives a way to wait for it to
        be woken. Look for what there is inside this, then wait: something
        that comes between the two still ends the wait."""
        waiter = (asyncio.get_running_loop(), asyncio.Event())
        self._add(self._targets, target_id, waiter)

        async def woken(seconds: float) -> None:
            try:
                await asyncio.wait_for(waiter[1].wait(), timeout=seconds)
            except TimeoutError:
                pass

        try:
            yield woken
        finally:
            self._discard(self._targets, target_id, waiter)

    def wake_target(self, target_id: str) -> None:
        self._tell(self._targets, target_id, asyncio.Event.set)

    # -- clients streaming a person's events -------------------------------------

    def subscribe(self, who: Audience) -> asyncio.Queue[str | None]:
        """Their events from now on. None ends them: see publish."""
        queue: asyncio.Queue[str | None] = asyncio.Queue(maxsize=self.BACKLOG)
        self._add(self._streams, who, (asyncio.get_running_loop(), queue))
        return queue

    def unsubscribe(self, who: Audience, queue: asyncio.Queue[str | None]) -> None:
        self._discard(self._streams, who, (asyncio.get_running_loop(), queue))

    def publish(self, who: Audience, event: str, data: dict[str, Any]) -> None:
        """One Server-Sent Event to every stream they have open. A stream
        too far behind to hold it is ended instead: its client connects again
        and reads everything afresh, rather than go on with something missing."""
        message = as_sent(event, data)

        def put(queue: asyncio.Queue[str | None]) -> None:
            if queue.full():
                self._end(who, queue)
            else:
                queue.put_nowait(message)

        self._tell(self._streams, who, put)

    def publish_lists(self, person_id: int, data: dict[str, Any]) -> None:
        self.publish(lists_of(person_id), 'issue-list', data)

    def read_again(self, person_id: int) -> None:
        """What this person may see has changed, not just something in it.
        Their streams end, dropping what was still on its way, so each client
        connects again and reads what they may see now."""
        self._tell(self._streams, person_id, lambda queue: self._end(person_id, queue))

    def _end(self, who: Audience, queue: asyncio.Queue[str | None]) -> None:
        self.unsubscribe(who, queue)
        while not queue.empty():
            queue.get_nowait()
        queue.put_nowait(None)
