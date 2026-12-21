"""Copies of the database, for when the original is lost or spoiled.

Each is a whole, consistent copy, made with SQLite's own backup while the
server goes on working. It holds everything the server knows (hashes of keys
and passwords, questions and answers, its notification key), so it is made
readable to its owner alone and deserves the same care as the database.
"""

from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path

#: How many copies are kept: two weeks of daily ones.
KEEP = 14
#: How old the newest copy is before the server makes another.
EVERY = 86400.0
PATTERN = 'eponine-*.sqlite3'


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
