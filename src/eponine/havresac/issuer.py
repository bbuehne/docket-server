"""Asking Eponine: whose key this is, what a ticket opens, and which bundles
waiting items still point to. Havresac knows nobody by itself.

An answer is kept for a minute, so a piece of a file, or a player's many small
requests, don't each cost Eponine a call; so a revoked key or an ended share
stops working here within that minute too. No answer is never taken for a no:
it is `Unreachable`, and whoever asked decides nothing.
"""

from __future__ import annotations

import hashlib
import threading
import time
from dataclasses import dataclass
from typing import Any

import httpx2

KEPT_FOR = 60.0
#: How many answers are kept at most: past it the oldest go.
KEPT = 2000
#: How many bundles are asked about at once.
AT_ONCE = 500


class Unreachable(Exception):
    """Eponine gave no usable answer."""


@dataclass(frozen=True)
class Caller:
    """Who a key acts for."""

    person: int
    kind: str
    label: str


@dataclass(frozen=True)
class Incoming:
    """The one file an `add` ticket lets in, and who sends it for what."""

    sender: int
    sender_name: str
    project: str
    title: str
    name: str
    type: str
    size: int
    digest: str


@dataclass(frozen=True)
class Ticket:
    """What a ticket Eponine gave out opens: `view` one bundle, `manage` all of
    its owner's, `add` the one file it names to their files, or `server`, for
    Eponine itself."""

    kind: str
    owner: int
    bundle: str
    expires_at: float
    file: Incoming | None = None


class Issuer:
    def __init__(self, address: str, transport: httpx2.BaseTransport | None = None) -> None:
        self._http = httpx2.Client(base_url=address, timeout=10.0, transport=transport)
        self._lock = threading.Lock()
        self._kept: dict[str, tuple[float, Any]] = {}

    def close(self) -> None:
        self._http.close()

    def _ask(self, method: str, path: str, **how: Any) -> httpx2.Response:
        try:
            answer = self._http.request(method, path, **how)
        except httpx2.HTTPError as error:
            raise Unreachable(str(error)) from None
        if answer.status_code >= 500 or answer.status_code == 429:
            raise Unreachable(f'Eponine answered {answer.status_code}')
        return answer

    def _once(self, what: str, secret: str, ask: Any) -> Any:
        """The answer kept for this secret, else a fresh one. Only its hash is
        held in memory, never the key itself."""
        name = f"{what}:{hashlib.sha256(secret.encode('utf-8', 'replace')).hexdigest()}"
        with self._lock:
            kept = self._kept.get(name)
            if kept is not None and time.monotonic() - kept[0] < KEPT_FOR:
                return kept[1]
        found = ask()
        with self._lock:
            self._kept.pop(name, None)
            self._kept[name] = (time.monotonic(), found)
            while len(self._kept) > KEPT:
                del self._kept[next(iter(self._kept))]
        return found

    def caller(self, key: str) -> Caller | None:
        def ask() -> Caller | None:
            answer = self._ask('GET', '/v1/files/whoami', headers={'Authorization': f'Bearer {key}'})
            if answer.status_code == 401:
                return None
            body = _body(answer)
            return Caller(int(body['person']), str(body['kind']), str(body['label']))

        return self._once('key', key, ask)

    def ticket(self, ticket: str) -> Ticket | None:
        def ask() -> Ticket | None:
            answer = self._ask('POST', '/v1/files/tickets/check', json={'ticket': ticket})
            if answer.status_code == 401:
                return None
            body = _body(answer)
            file = body.get('file')
            return Ticket(str(body['kind']), int(body['owner']), str(body['bundle']), float(body['expiresAt']),
                          None if file is None else Incoming(
                              int(file['sender']), str(file['senderName']), str(file['project']), str(file['title']),
                              str(file['name']), str(file['type']), int(file['size']), str(file['digest'])))

        return self._once('ticket', ticket, ask)

    def in_use(self, bundles: list[tuple[str, int]]) -> tuple[set[str], set[str]]:
        """Which of these bundles, each with its owner, something of that
        owner's still points to; and which of those other people are shown."""
        found: set[str] = set()
        shown: set[str] = set()
        for at in range(0, len(bundles), AT_ONCE):
            some = bundles[at:at + AT_ONCE]
            answer = self._ask('POST', '/v1/files/in-use',
                               json={'bundles': [{'bundle': bundle, 'owner': owner} for bundle, owner in some]})
            body = _body(answer)
            found.update(str(one) for one in body['inUse'])
            # An Eponine from before stakeholder questions had files says nothing of it.
            shown.update(str(one) for one in body.get('shown', []))
        return found, shown


def _body(answer: httpx2.Response) -> dict[str, Any]:
    if answer.status_code != 200:
        raise Unreachable(f'Eponine answered {answer.status_code}: is it new enough, and told of Havresac?')
    try:
        body = answer.json()
    except ValueError:
        raise Unreachable('Eponine\'s answer could not be read') from None
    if not isinstance(body, dict):
        raise Unreachable('Eponine\'s answer could not be read')
    return body
