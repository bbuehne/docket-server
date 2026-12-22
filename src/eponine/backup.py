"""Copies of the database, for when the original is lost or spoiled, and a
warning when they stop being made.

Each is a whole, consistent copy, made with SQLite's own backup while the
server goes on working. It holds everything the server knows (hashes of keys
and passwords, questions and answers, its notification key), so it is made
readable to its owner alone and deserves the same care as the database.

A copy that quietly stops being made is found out on the day it is needed. So
the server watches two things for the person named with `backup-watch`: its own
daily copy, and the copy kept elsewhere, which whatever makes it reports with
`backup-copied`. It can't warn of anything while it is itself down.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import time
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .push import Pusher
    from .store import Store

log = logging.getLogger(__name__)

#: How many copies are kept: two weeks of daily ones.
KEEP = 14
#: How old the newest copy is before the server makes another.
EVERY = 86400.0
PATTERN = 'eponine-*.sqlite3'
#: How old the newest daily copy is before someone is told: a day late.
DAILY_LATE = 2 * 86400.0
#: How long since a copy elsewhere was reported before someone is told. Longer,
#: since what makes it may be a computer that is off for a weekend.
ELSEWHERE_LATE = 3 * 86400.0
#: How often someone is told again while it stays so.
WARN_AGAIN = 7 * 86400.0

#: What the server notes for itself (Store.note).
WATCHER = 'backup_watcher'                 # the person told, by id
COPIED = 'backup_copied_elsewhere_at'      # absent: nobody makes such copies
WARNED = 'backup_warned_'                  # and which: daily, elsewhere


def backup(db: str | Path, folder: str | Path, keep: int = KEEP) -> Path:
    """Copies the database into `folder` and deletes all but the newest
    `keep` copies. Raises OSError or sqlite3.Error, having left no half copy."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime('%Y%m%d-%H%M%S', time.gmtime()) + f'-{time.time_ns() % 1_000_000_000:09d}'
    made = folder / f'eponine-{stamp}.sqlite3'
    part = made.with_suffix('.part')
    try:
        os.close(os.open(part, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        # mode=ro: a wrong path is an error, not a new empty database.
        source = sqlite3.connect(f'{Path(db).resolve().as_uri()}?mode=ro', uri=True, timeout=30)
        try:
            copy = sqlite3.connect(part)
            try:
                source.backup(copy)
            finally:
                copy.close()
        finally:
            source.close()
        part.replace(made)
    finally:
        part.unlink(missing_ok=True)
    for old in sorted(folder.glob(PATTERN))[:-keep]:
        old.unlink(missing_ok=True)
    return made


def is_due(folder: str | Path, now: float | None = None) -> bool:
    """Whether the newest copy is a day old, or there is none."""
    made = [copy.stat().st_mtime for copy in Path(folder).glob(PATTERN)]
    return not made or (time.time() if now is None else now) - max(made) >= EVERY


def newest(folder: str | Path) -> float | None:
    """When the newest copy was made; None when there is none to be seen."""
    try:
        return max((copy.stat().st_mtime for copy in Path(folder).glob(PATTERN)), default=None)
    except OSError:
        return None


def late(store: Store, folder: str | Path | None) -> dict[str, str]:
    """Which backups have stopped, each with what to say of it. Nothing said
    here is private, so it shows on a locked screen."""
    now, found = store.now(), {}
    if folder is not None:
        made = newest(folder)
        if made is None:
            found['daily'] = 'The server has no daily backup, and could not make one.'
        elif now - made >= DAILY_LATE:
            found['daily'] = f"The server's daily backups have stopped. The last was {days(now - made)} ago."
    copied = store.noted(COPIED)
    if copied is not None and now - float(copied) >= ELSEWHERE_LATE:
        found['elsewhere'] = ('Backups are no longer being copied off the server. '
                              f'The last copy was {days(now - float(copied))} ago.')
    return found


def days(seconds: float) -> str:
    count = int(seconds // 86400)
    return '1 day' if count == 1 else f'{count} days'


def warn_if_late(store: Store, push: Pusher, folder: str | Path | None) -> None:
    """Tells the person who watches of each backup that has stopped: once,
    then weekly while it stays so, and afresh if it stops again later."""
    found = late(store, folder)
    for which in ('daily', 'elsewhere'):
        if which not in found:
            store.note(WARNED + which, None)
    watcher = store.noted(WATCHER)
    if watcher is None:
        return
    for which, words in found.items():
        warned = store.noted(WARNED + which)
        if warned is not None and store.now() - float(warned) < WARN_AGAIN:
            continue
        if tell(store, push, int(watcher), words):
            store.note(WARNED + which, str(store.now()))
        else:
            log.warning('%s Nobody could be told: no device of theirs took the notification.', words)


def tell(store: Store, push: Pusher, person_id: int, words: str) -> int:
    """Notifies the person's devices, whatever their threshold. Returns how
    many took it."""
    item = {'id': 'backup', 'kind': 'task', 'title': words, 'meta': {'ifUnanswered': 'blocked'}}
    return push.notify(person_id, [item], '', None, 'backup')
