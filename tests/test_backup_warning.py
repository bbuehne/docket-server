"""Being told when backups stop, and a database that can't be written."""

from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from eponine import backup_watch_command, main
from eponine.app import create_app
from eponine.backup import COPIED, WATCHER, warn_if_late
from eponine.migrations import DatabaseNotWritable
from eponine.push import Pusher
from eponine.store import Store
from test_apns import TOKEN, FakeApple, sender
from test_server import Clock, make_key

DAY = 86400


class Watched:
    """A server's store with one person who watches, and their iPhone."""

    def __init__(self, folder: Path) -> None:
        self.clock, self.apple, self.folder = Clock(), FakeApple(), folder / 'backups'
        self.folder.mkdir()
        self.store = Store(folder / 'e.sqlite3', now=self.clock)
        self.sam = self.store.add_person('sam')
        make_key(self.store, self.sam, 'client', {'see'}, 'iPhone')
        key = self.store.key_for(self.secret())
        assert key is not None
        # At the highest threshold: a backup warning reaches it all the same.
        self.store.add_apns_device(key, TOKEN, 'production', False, 'blocked')
        self.push = Pusher(self.store, send=lambda **kwargs: None, apns=sender(self.apple), later=lambda s, do: None)
        self.store.note(WATCHER, str(self.sam))

    def secret(self) -> str:
        secret = 'dkc_for-this-test'
        self.store.add_key(self.sam, 'phone', 'client', {'see'}, secret)
        return secret

    def daily(self) -> None:
        made = self.folder / 'eponine-1.sqlite3'
        made.touch()
        os.utime(made, (self.clock(), self.clock()))

    def told(self) -> list[str]:
        """What a look at the backups says now."""
        self.apple.sent.clear()
        warn_if_late(self.store, self.push, self.folder)
        return [message['body']['aps']['alert']['body'] for message in self.apple.sent]


@pytest.fixture
def watched(tmp_path: Path) -> Iterator[Watched]:
    made = Watched(tmp_path)
    yield made
    made.store.close()


def test_daily_backups_that_stop_are_told_once_then_weekly(watched: Watched) -> None:
    watched.daily()
    assert watched.told() == []
    watched.clock.advance(2 * DAY - 1)
    assert watched.told() == []
    watched.clock.advance(1)
    assert watched.told() == ["The server's daily backups have stopped. The last was 2 days ago."]
    assert watched.apple.sent[0]['body']['aps']['alert']['title'] == 'Backup warning'
    assert watched.told() == [], 'not every hour'
    watched.clock.advance(7 * DAY)
    assert watched.told() == ["The server's daily backups have stopped. The last was 9 days ago."]
    watched.daily()
    assert watched.told() == []
    watched.clock.advance(2 * DAY)
    assert len(watched.told()) == 1, 'afresh when they stop again, without waiting a week'


def test_no_daily_backup_at_all_is_told(watched: Watched) -> None:
    assert watched.told() == ['The server has no daily backup, and could not make one.']


def test_copies_elsewhere_are_watched_only_once_something_reports_them(watched: Watched) -> None:
    watched.daily()
    watched.store.note(COPIED, str(watched.clock()))
    watched.clock.advance(3 * DAY)
    watched.daily()
    assert watched.told() == ['Backups are no longer being copied off the server. The last copy was 3 days ago.']
    watched.store.note(COPIED, None)
    watched.clock.advance(30 * DAY)
    watched.daily()
    assert watched.told() == []


def test_a_warning_nobody_got_is_tried_at_the_next_look(watched: Watched) -> None:
    watched.apple.answer = (503, 'ServiceUnavailable')
    assert len(watched.told()) == 1
    watched.apple.answer = (200, '')
    assert len(watched.told()) == 1
    assert watched.told() == []


@pytest.mark.parametrize('how', [['sam'], ['off', 'sam']])
def test_someone_who_starts_to_watch_is_told_though_another_was(watched: Watched, tmp_path: Path, how: list[str]) -> None:
    assert len(watched.told()) == 1 and watched.told() == []
    for name in how:
        backup_watch_command(watched.store, name)
    assert len(watched.told()) == 1


def test_nobody_is_told_when_nobody_watches(watched: Watched) -> None:
    watched.store.note(WATCHER, None)
    assert watched.told() == []


def test_the_running_server_looks_by_itself(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr('eponine.app.PURGE_EVERY', 0.02)
    monkeypatch.setattr('eponine.app.backup', lambda *_: (_ for _ in ()).throw(OSError('disk full')))
    apple = FakeApple()
    pusher = Pusher(Store(':memory:'), send=lambda **kwargs: None, apns=sender(apple))
    app = create_app(tmp_path / 'e.sqlite3', pusher=pusher, backups=tmp_path / 'backups')
    store: Store = app.state.store
    sam = store.add_person('sam')
    store.add_key(sam, 'phone', 'client', {'see'}, 'dkc_for-this-test')
    key = store.key_for('dkc_for-this-test')
    assert key is not None
    store.add_apns_device(key, TOKEN, 'production', False)
    store.note(WATCHER, str(sam))
    with TestClient(app):
        deadline = time.monotonic() + 5
        while not apple.sent and time.monotonic() < deadline:
            time.sleep(0.02)
        time.sleep(0.2)
    assert len(apple.sent) == 1, 'once, however often it looks'


def test_the_commands(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / 'e.sqlite3'
    store = Store(db)
    sam = store.add_person('sam')
    assert main(['--db', str(db), 'backup-watch', 'nobody']) == 1
    assert main(['--db', str(db), 'backup-watch', 'sam']) == 1, 'no device took the test'
    assert 'turn on notifications' in capsys.readouterr().err
    assert store.noted(WATCHER) == str(sam)
    assert main(['--db', str(db), 'backup-copied']) == 0
    assert abs(float(store.noted(COPIED) or 0) - time.time()) < 60
    assert main(['--db', str(db), 'backup-copied', '--stop']) == 0
    assert main(['--db', str(db), 'backup-watch', 'off']) == 0
    assert store.noted(COPIED) is None and store.noted(WATCHER) is None
    store.close()


def test_a_database_that_cannot_be_written_is_refused_in_words(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / 'e.sqlite3'
    Store(db).close()
    os.chmod(db, 0o444)
    try:
        if os.name != 'nt' and os.geteuid() == 0:
            pytest.skip('root writes to anything')
        with pytest.raises(DatabaseNotWritable):
            Store(db)
        assert main(['--db', str(db), 'person', 'add', 'sam']) == 1
        assert 'may not write to it' in capsys.readouterr().err
    finally:
        # On Linux the refused tries leave -wal and -shm files as read-only as
        # the database was; the message names them.
        for left in tmp_path.glob('e.sqlite3*'):
            os.chmod(left, 0o644)
    Store(db).close()


def test_a_busy_database_is_not_taken_for_an_unwritable_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = tmp_path / 'e.sqlite3'
    Store(db).close()
    other = sqlite3.connect(db, isolation_level=None)
    other.execute('BEGIN IMMEDIATE')
    connect = sqlite3.connect
    monkeypatch.setattr('eponine.store.sqlite3.connect', lambda *a, **k: connect(*a, **k, timeout=0.1))
    with pytest.raises(sqlite3.OperationalError, match='locked'):
        Store(db)
    other.close()
