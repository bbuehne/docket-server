"""What Havresac holds: bundles of files, and why each is kept.

A bundle is one or more files with a title, whose owner is a person Eponine
knows by number. Records are in one SQLite file, the files themselves in a
folder beside it: `files/<bundle>/<number>`, or `.part` while pieces are still
arriving. No name a caller chose is ever part of a path: a bundle's id is
letters and digits only, and a file goes by its number.

When a bundle goes is worked out from what is recorded, never stored as a
decision someone must remember to change:

- pointed to by a waiting item: `unanswered_days` after it was made;
- no longer pointed to: `after_answer_days` after that was first noticed;
- never pointed to: `shared_days` after it was made;
- kept longer by its owner: until then, or until they remove it.

The numbers of days are the ones in force when it was made, so a change to the
settings never makes files already here go sooner.
"""

from __future__ import annotations

import contextlib
import errno
import logging
import os
import re
import shutil
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Set
from pathlib import Path
from typing import Any, BinaryIO

from . import digest, types
from .config import GIB, MIB, Settings

log = logging.getLogger(__name__)

DAY = 86400.0
#: How long the record of a bundle whose files are gone is kept, so a question
#: can still say when they went.
REMEMBERED = 30 * DAY
#: A stray file is left alone for this long: something may be about to use it.
STRAY_AFTER = DAY
#: `kept_until` for a bundle its owner keeps until they remove it.
FOR_GOOD = -1.0

BUNDLE_ID = re.compile(r'^[a-z0-9]{26,64}$')
FILE_NAME = re.compile(r'^(\d{1,3})(\.part)?$')

MIGRATIONS = (
    """
    CREATE TABLE bundles (
      id TEXT PRIMARY KEY,
      owner INTEGER NOT NULL,
      fingerprint TEXT NOT NULL,
      title TEXT NOT NULL,
      note TEXT NOT NULL,
      project TEXT NOT NULL,
      made_by TEXT NOT NULL,
      made_at REAL NOT NULL,
      used_at REAL,
      released_at REAL,
      after_answer_days INTEGER NOT NULL,
      unanswered_days INTEGER NOT NULL,
      shared_days INTEGER NOT NULL,
      kept_until REAL,
      wants_notice INTEGER NOT NULL DEFAULT 0,
      told_for REAL,
      reminded_at REAL,
      gone_at REAL,
      gone_why TEXT
    );
    CREATE INDEX bundles_of_owner ON bundles (owner);
    CREATE TABLE files (
      bundle TEXT NOT NULL REFERENCES bundles (id) ON DELETE CASCADE,
      number INTEGER NOT NULL,
      label TEXT NOT NULL,
      name TEXT NOT NULL,
      type TEXT NOT NULL,
      size INTEGER NOT NULL,
      digest TEXT NOT NULL,
      pieces TEXT NOT NULL,
      state TEXT NOT NULL,
      why TEXT,
      changed_at REAL NOT NULL,
      PRIMARY KEY (bundle, number)
    );
    CREATE TABLE arrived (
      bundle TEXT NOT NULL,
      number INTEGER NOT NULL,
      piece INTEGER NOT NULL,
      PRIMARY KEY (bundle, number, piece),
      FOREIGN KEY (bundle, number) REFERENCES files (bundle, number) ON DELETE CASCADE
    );
    CREATE TABLE notes (name TEXT PRIMARY KEY, value TEXT NOT NULL);
    """,
    """
    CREATE TABLE templates (
      id TEXT PRIMARY KEY,
      owner INTEGER NOT NULL,
      name TEXT NOT NULL,
      about TEXT NOT NULL,
      made_at REAL NOT NULL,
      version INTEGER NOT NULL
    );
    CREATE INDEX templates_of_owner ON templates (owner);
    CREATE TABLE versions (
      template TEXT NOT NULL REFERENCES templates (id) ON DELETE CASCADE,
      number INTEGER NOT NULL,
      size INTEGER NOT NULL,
      digest TEXT NOT NULL,
      made_at REAL NOT NULL,
      PRIMARY KEY (template, number)
    );
    """,
    # Who sent a bundle in, when that isn't one of its owner's own tools.
    """
    ALTER TABLE bundles ADD COLUMN sent_by INTEGER;
    """,
)


class Refused(Exception):
    """Something Havresac won't do: `code` for a program, the text for a person."""

    def __init__(self, status: int, code: str, words: str) -> None:
        super().__init__(words)
        self.status = status
        self.code = code


def gone_from_here() -> Refused:
    return Refused(404, 'not_found', 'there is no such file here')


class Shelf:
    def __init__(self, folder: str | Path, settings: Settings, now: Callable[[], float] = time.time,
                 free: Callable[[Path], int] = lambda path: shutil.disk_usage(path).free) -> None:
        self.settings = settings
        self.now = now
        self.free = free
        self.folder = Path(folder)
        self.files = self.folder / 'files'
        self.files.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self.folder / 'havresac.sqlite3', check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute('PRAGMA journal_mode = WAL')
        self._db.execute('PRAGMA foreign_keys = ON')
        self._db.execute('PRAGMA busy_timeout = 5000')
        self._migrate()
        self._take_up()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _migrate(self) -> None:
        at = self._db.execute('PRAGMA user_version').fetchone()[0]
        if at > len(MIGRATIONS):
            raise RuntimeError('this data was written by a newer Havresac')
        for number, script in enumerate(MIGRATIONS[at:], start=at + 1):
            self._db.executescript(f'BEGIN; {script} PRAGMA user_version = {number}; COMMIT;')

    def _take_up(self) -> None:
        """Finishes what a stop between two steps left half done: a file whose
        every piece had come but that was never called ready."""
        for row in self._all("SELECT * FROM files WHERE state = 'waiting'"):
            if self.missing(row):
                continue
            part = self.path(row['bundle'], row['number'], is_part=True)
            if self.path(row['bundle'], row['number']).is_file():
                self._settle(row, 'ready', None)
            elif part.is_file():
                with contextlib.suppress(Refused):
                    self._finish(row, part)
            else:
                self._settle(row, 'gone', 'missing')

    @contextlib.contextmanager
    def _change(self) -> Iterator[sqlite3.Connection]:
        """One change, whole or not at all, and one at a time."""
        with self._lock:
            self._db.execute('BEGIN IMMEDIATE')
            try:
                yield self._db
            except BaseException:
                self._db.execute('ROLLBACK')
                raise
            self._db.execute('COMMIT')

    def _all(self, sql: str, values: Iterable[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, tuple(values)).fetchall()

    def _one(self, sql: str, values: Iterable[Any] = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._db.execute(sql, tuple(values)).fetchone()

    # -- making a bundle, and its files arriving ---------------------------------

    def add(self, bundle: str, owner: int, made_by: str, fingerprint: str, title: str, note: str, project: str,
            files: list[dict[str, Any]], attached: bool = False, sent_by: int | None = None) -> None:
        """A new bundle, its files still to come. Sent again just the same, it
        changes nothing: a sender that heard no reply may simply repeat it. An
        upload given up on as unfinished is opened again by it, from the start."""
        with self._change() as db:
            known = db.execute('SELECT * FROM bundles WHERE id = ?', (bundle,)).fetchone()
            if known is not None:
                if known['owner'] == owner and known['fingerprint'] == fingerprint:
                    self._reopen(db, known, files, title, note, project, attached)
                    return
                raise Refused(409, 'id_taken', 'that bundle id is in use for something else')
            for one in files:
                self._acceptable(one, sent_by is not None)
            self._room_for(db, owner, sum(one['size'] for one in files), sent_by, project)
            keep = self.settings.keep
            db.execute('INSERT INTO bundles (id, owner, fingerprint, title, note, project, made_by, made_at, used_at,'
                       ' after_answer_days, unanswered_days, shared_days, sent_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                       (bundle, owner, fingerprint, title, note, project, made_by, self.now(),
                        self.now() if attached else None,
                        keep.after_answer_days, keep.unanswered_days, keep.shared_days, sent_by))
            db.executemany("INSERT INTO files (bundle, number, label, name, type, size, digest, pieces, state, changed_at)"
                           " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'waiting', ?)",
                           [(bundle, number, one['label'], one['name'], one['type'], one['size'], one['digest'],
                             ''.join(one['pieces']), self.now()) for number, one in enumerate(files)])

    def _room_for(self, db: sqlite3.Connection, owner: int, total: int, sent_by: int | None = None,
                  project: str = '') -> None:
        if sent_by is not None:
            theirs = db.execute("SELECT COALESCE(SUM(size), 0) FROM files JOIN bundles ON bundles.id = files.bundle"
                                " WHERE owner = ? AND sent_by = ? AND project = ? AND files.state IN ('waiting', 'ready')",
                                (owner, sent_by, project)).fetchone()[0]
            if theirs + total > self.settings.sender_bytes:
                raise Refused(507, 'no_space', 'your files here would take more than the '
                                               f'{self.settings.sizes.uploads_per_person_gb} GB one person may send in for a project')
        held = db.execute("SELECT COALESCE(SUM(size), 0) FROM files JOIN bundles ON bundles.id = files.bundle"
                          " WHERE owner = ? AND files.state IN ('waiting', 'ready')", (owner,)).fetchone()[0]
        held += db.execute('SELECT COALESCE(SUM(size), 0) FROM versions JOIN templates ON templates.id = versions.template'
                           ' WHERE owner = ?', (owner,)).fetchone()[0]
        if held + total > self.settings.person_bytes:
            raise Refused(507, 'no_space', 'the files would take more than the '
                                           f'{self.settings.sizes.total_per_person_gb} GB each person has here')
        # What is promised to uploads under way is counted as used already.
        promised = db.execute("SELECT COALESCE(SUM(size), 0) FROM files WHERE state = 'waiting'").fetchone()[0]
        if self.free(self.files) - promised - total < self.settings.sizes.leave_free_gb * GIB:
            raise Refused(507, 'no_space', 'the server has no room for these files')

    def _reopen(self, db: sqlite3.Connection, known: sqlite3.Row, files: list[dict[str, Any]], title: str, note: str,
                project: str, attached: bool) -> None:
        """Takes up again the files given up on because nobody finished them,
        as after a computer slept for days: an item may still point to them.
        What was withdrawn, deleted or due stays gone."""
        if known['gone_at'] is not None and known['gone_why'] != 'unfinished':
            return
        numbers = [row['number'] for row in db.execute(
            "SELECT number FROM files WHERE bundle = ? AND state = 'refused' AND why = 'unfinished'", (known['id'],))]
        if not numbers:
            return
        for number in numbers:
            self._acceptable(files[number], known['sent_by'] is not None)
        self._room_for(db, known['owner'], sum(files[number]['size'] for number in numbers), known['sent_by'], project)
        db.executemany("UPDATE files SET state = 'waiting', why = NULL, changed_at = ? WHERE bundle = ? AND number = ?",
                       [(self.now(), known['id'], number) for number in numbers])
        if known['gone_at'] is not None:
            db.execute('UPDATE bundles SET gone_at = NULL, gone_why = NULL, title = ?, note = ?, project = ?, made_at = ?,'
                       ' used_at = ?, released_at = NULL WHERE id = ?',
                       (title, note, project, self.now(), self.now() if attached else None, known['id']))

    def _acceptable(self, one: dict[str, Any], is_sent_in: bool = False) -> None:
        sizes, kinds = self.settings.sizes, self.settings.types
        most, families = (sizes.uploaded_file_mb, kinds.uploaded) if is_sent_in else (sizes.attached_file_mb, kinds.attached)
        if one['size'] > most * MIB:
            raise Refused(413, 'too_large', f"{one['label']} is larger than the {most} MB a file may be here")
        # A page runs a script, which only the owner's own tools may bring.
        is_page = one['type'] == types.PAGE and self.settings.server.pages is not None and not is_sent_in
        if is_page and one['size'] > types.PAGE_BYTES:
            raise Refused(413, 'too_large', f"{one['label']} is larger than the {types.PAGE_BYTES // 2 ** 20} MB a page may be here")
        if not is_page and one['type'] not in types.endings(list(families)).values():
            raise Refused(415, 'type_not_accepted', f"{one['label']} is {one['type']}, which is not accepted here")
        if len(one['pieces']) != digest.pieces_of(one['size']) or digest.of_pieces(one['pieces']) != one['digest']:
            raise Refused(422, 'digest_mismatch', f"the pieces listed for {one['label']} don't make up its digest")

    def bundle(self, bundle: str) -> sqlite3.Row | None:
        return self._one('SELECT * FROM bundles WHERE id = ?', (bundle,))

    def owned(self, bundle: str, owner: int) -> sqlite3.Row:
        """Someone else's answers as missing: a key learns nothing of what
        other people have."""
        row = self.bundle(bundle)
        if row is None or row['owner'] != owner:
            raise gone_from_here()
        return row

    def file(self, bundle: str, number: int) -> sqlite3.Row:
        row = self._one('SELECT * FROM files WHERE bundle = ? AND number = ?', (bundle, number))
        if row is None:
            raise gone_from_here()
        return row

    def missing(self, row: sqlite3.Row) -> list[int]:
        """Which pieces of a file are still to come."""
        if row['state'] != 'waiting':
            return []
        here = {one['piece'] for one in self._all('SELECT piece FROM arrived WHERE bundle = ? AND number = ?',
                                                  (row['bundle'], row['number']))}
        return [piece for piece in range(digest.pieces_of(row['size'])) if piece not in here]

    def path(self, bundle: str, number: int, is_part: bool = False) -> Path:
        assert BUNDLE_ID.match(bundle)
        return self.files / bundle / f"{number}{'.part' if is_part else ''}"

    def take_piece(self, bundle: str, owner: int, number: int, piece: int, data: bytes, sha256: str) -> None:
        """A piece of a file, already hashed. The last one to come finishes
        the file, if its first bytes are those of the type it was said to be."""
        self.owned(bundle, owner)
        row = self.file(bundle, number)
        if row['state'] == 'ready':
            return  # Sent again after its reply was lost.
        if row['state'] != 'waiting':
            raise Refused(410, 'not_wanted', 'this file is no longer wanted here')
        if not 0 <= piece < digest.pieces_of(row['size']):
            raise Refused(404, 'not_found', 'this file has no such piece')
        if len(data) != digest.piece_size(row['size'], piece) or sha256 != row['pieces'][piece * 64:piece * 64 + 64]:
            raise Refused(422, 'digest_mismatch', 'this piece is not the one that was listed')
        with self._lock:
            # Looked at again now nothing else can change it: it may have been
            # withdrawn while this piece was on its way.
            if self.file(bundle, number)['state'] != 'waiting':
                raise Refused(410, 'not_wanted', 'this file is no longer wanted here')
            part = self.path(bundle, number, is_part=True)
            try:
                part.parent.mkdir(exist_ok=True)
                with open(part, 'r+b' if part.exists() else 'w+b') as file:
                    file.seek(piece * digest.PIECE)
                    file.write(data)
                    _to_disk(file)
            except OSError as error:
                if error.errno in (errno.ENOSPC, errno.EDQUOT):
                    raise Refused(507, 'no_space', 'the server has no room for this file') from None
                raise
            with self._change() as db:
                db.execute('INSERT OR IGNORE INTO arrived (bundle, number, piece) VALUES (?, ?, ?)', (bundle, number, piece))
                db.execute('UPDATE files SET changed_at = ? WHERE bundle = ? AND number = ?', (self.now(), bundle, number))
            if not self.missing(self.file(bundle, number)):
                self._finish(row, part)

    def _finish(self, row: sqlite3.Row, part: Path) -> None:
        with open(part, 'rb') as file:
            head = file.read(types.HEAD)
        if not types.looks_like(row['type'], head):
            self._settle(row, 'refused', 'type')
            raise Refused(415, 'type_not_accepted', f"{row['label']} is not the {row['type']} it was said to be")
        part.replace(self.path(row['bundle'], row['number']))
        self._settle(row, 'ready', None)

    def _settle(self, row: sqlite3.Row, state: str, why: str | None) -> None:
        """A file's upload is over, or the file is: its bytes go unless it is
        ready, and so do its names once it has gone."""
        with self._change() as db:
            db.execute('UPDATE files SET state = ?, why = ?, changed_at = ? WHERE bundle = ? AND number = ?',
                       (state, why, self.now(), row['bundle'], row['number']))
            db.execute('DELETE FROM arrived WHERE bundle = ? AND number = ?', (row['bundle'], row['number']))
            if state == 'gone':
                db.execute("UPDATE files SET label = '', name = '' WHERE bundle = ? AND number = ?",
                           (row['bundle'], row['number']))
        if state != 'ready':
            for is_part in (False, True):
                self.path(row['bundle'], row['number'], is_part).unlink(missing_ok=True)

    # -- taking away --------------------------------------------------------------

    def remove(self, bundle: str, why: str) -> None:
        """Deletes a bundle's files now. The record that they were here stays
        a while, without their names, so a question can say when they went.
        A file that can't be deleted (it is open, on Windows) is said, and the
        bundle stays listed as here, to be tried again."""
        with self._lock:
            for row in self._all("SELECT * FROM files WHERE bundle = ? AND state NOT IN ('gone', 'refused')", (bundle,)):
                for is_part in (False, True):
                    self.path(bundle, row['number'], is_part).unlink(missing_ok=True)
                self._settle(row, 'gone', why)
            with contextlib.suppress(OSError):
                (self.files / bundle).rmdir()
            with self._change() as db:
                db.execute("UPDATE bundles SET gone_at = ?, gone_why = ?, title = '', note = '', project = ''"
                           ' WHERE id = ? AND gone_at IS NULL', (self.now(), why, bundle))

    def keep(self, bundle: str, days: int | None, for_good: bool, wants_notice: bool | None) -> None:
        with self._change() as db:
            if days is not None or for_good:
                until = FOR_GOOD if for_good else self.now() + (days or 0) * DAY
                db.execute('UPDATE bundles SET kept_until = ?, reminded_at = ?, told_for = NULL WHERE id = ?',
                           (until, self.now(), bundle))
            if wants_notice is not None:
                db.execute('UPDATE bundles SET wants_notice = ? WHERE id = ?', (int(wants_notice), bundle))

    # -- when each goes -------------------------------------------------------------

    def goes_at(self, row: sqlite3.Row) -> float | None:
        """When a bundle's files go; None when its owner keeps them for good."""
        if row['kept_until'] == FOR_GOOD:
            return None
        if row['used_at'] is None:
            by_rule = row['made_at'] + row['shared_days'] * DAY
        else:
            by_rule = row['made_at'] + row['unanswered_days'] * DAY
            if row['released_at'] is not None:
                by_rule = min(by_rule, row['released_at'] + row['after_answer_days'] * DAY)
        return max(by_rule, row['kept_until'] or 0.0)

    def here(self, owner: int | None = None) -> list[sqlite3.Row]:
        """The bundles whose files haven't gone, newest first."""
        if owner is None:
            return self._all('SELECT * FROM bundles WHERE gone_at IS NULL ORDER BY made_at DESC')
        return self._all('SELECT * FROM bundles WHERE gone_at IS NULL AND owner = ? ORDER BY made_at DESC', (owner,))

    def files_of(self, bundle: str) -> list[sqlite3.Row]:
        return self._all('SELECT * FROM files WHERE bundle = ? ORDER BY number', (bundle,))

    def note_uses(self, asked: Iterable[str], in_use: set[str], shown: Set[str] = frozenset()) -> None:
        """What Eponine said of the bundles it was asked about: those waiting
        items point to, and by omission those none does. One that is pointed
        to again (its session came back) stops counting down. One
        that others are `shown` is kept no longer than what is shared, however
        long it is waited on."""
        now = self.now()
        with self._change() as db:
            for bundle in asked:
                if bundle in in_use:
                    db.execute('UPDATE bundles SET used_at = ?, released_at = NULL WHERE id = ?', (now, bundle))
                    if bundle in shown:
                        db.execute('UPDATE bundles SET unanswered_days = MIN(unanswered_days, shared_days)'
                                   ' WHERE id = ?', (bundle,))
                else:
                    db.execute('UPDATE bundles SET released_at = ? WHERE id = ? AND used_at IS NOT NULL'
                               ' AND released_at IS NULL', (now, bundle))

    # -- cleaning up ------------------------------------------------------------------

    def tidy(self) -> int:
        """Deletes what is due, uploads nobody finished, and files no record
        knows; marks records whose file is missing. Returns how many failed."""
        now, failed = self.now(), 0
        with self._lock:
            for row in self._all("SELECT * FROM files WHERE state = 'waiting' AND changed_at < ?",
                                 (now - self.settings.keep.unfinished_upload_hours * 3600,)):
                failed += self._tried(lambda row=row: self._settle(row, 'refused', 'unfinished'), row['bundle'])
            for row in self.here():
                goes = self.goes_at(row)
                if goes is not None and goes <= now:
                    failed += self._tried(lambda row=row: self.remove(row['id'], 'due'), row['id'])
                elif not any(one['state'] in ('waiting', 'ready') for one in self.files_of(row['id'])):
                    # Nothing of it ever arrived, or all of it is gone.
                    failed += self._tried(lambda row=row: self.remove(row['id'], 'unfinished'), row['id'])
            for row in self._all("SELECT * FROM files WHERE state = 'ready'"):
                if not self.path(row['bundle'], row['number']).is_file():
                    log.warning('a file of bundle %s is missing from the disk', row['bundle'])
                    self._settle(row, 'gone', 'missing')
            failed += self._strays(now)
            with self._change() as db:
                db.execute('DELETE FROM bundles WHERE gone_at < ?', (now - REMEMBERED,))
                if not failed:
                    db.execute("INSERT INTO notes VALUES ('tidied', ?) ON CONFLICT (name) DO UPDATE SET value = excluded.value",
                               (str(now),))
        return failed

    def _tried(self, what: Callable[[], None], bundle: str) -> int:
        try:
            what()
        except OSError as error:
            log.warning('bundle %s could not be deleted, and will be tried again: %s', bundle, error)
            return 1
        return 0

    def _strays(self, now: float) -> int:
        """Files in Havresac's own folder that no record knows. Only what it
        could have written itself is touched: anything else was put there by
        someone, and is left."""
        failed = 0
        known = {(row['bundle'], row['number'], row['state'])
                 for row in self._all("SELECT bundle, number, state FROM files WHERE state IN ('waiting', 'ready')")}
        for folder in self.files.iterdir():
            if not BUNDLE_ID.match(folder.name) or folder.is_symlink() or not folder.is_dir():
                continue
            for file in folder.iterdir():
                named = FILE_NAME.match(file.name)
                if named is None or file.is_symlink():
                    continue
                if (folder.name, int(named[1]), 'waiting' if named[2] else 'ready') in known:
                    continue
                if now - file.stat().st_mtime > STRAY_AFTER:
                    failed += self._tried(lambda file=file: file.unlink(missing_ok=True), folder.name)
            with contextlib.suppress(OSError):
                folder.rmdir()  # Only when nothing is left in it.
        return failed

    def tidied_at(self) -> float:
        """When cleaning up last went well, or when this began, if never."""
        row = self._one("SELECT value FROM notes WHERE name = 'tidied'")
        if row is not None:
            return float(row['value'])
        with self._change() as db:
            db.execute("INSERT OR IGNORE INTO notes VALUES ('tidied', ?)", (str(self.now()),))
        return self.now()

    # -- what to tell people -------------------------------------------------------------

    def notices(self) -> list[dict[str, Any]]:
        """What each owner should be told, once each: files they asked to hear
        of, soon to go; and files kept for good, every so often."""
        now, keep, found = self.now(), self.settings.keep, []
        for row in self.here():
            goes = self.goes_at(row)
            if goes is None:
                if now - (row['reminded_at'] or row['made_at']) >= keep.reminder_days * DAY:
                    found.append({'id': row['id'], 'owner': row['owner'], 'kind': 'kept', 'goesAt': None})
            elif row['wants_notice'] and goes - now <= keep.notice_days * DAY and row['told_for'] != goes:
                found.append({'id': row['id'], 'owner': row['owner'], 'kind': 'going', 'goesAt': goes})
        return found

    def told(self, bundle: str, goes_at: float | None) -> None:
        with self._change() as db:
            if goes_at is None:
                db.execute('UPDATE bundles SET reminded_at = ? WHERE id = ?', (self.now(), bundle))
            else:
                db.execute('UPDATE bundles SET told_for = ? WHERE id = ?', (goes_at, bundle))


def _to_disk(file: BinaryIO) -> None:
    """Written for good before the sender is told so: it won't send it twice."""
    file.flush()
    os.fsync(file.fileno())
