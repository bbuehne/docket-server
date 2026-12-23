"""When things go wrong: requests that hide their size, sessions that vanish,
a push service that is down, a failed cleanup, a lost disk, a stop with pages
open."""

from __future__ import annotations

import asyncio
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

import httpx2
import pytest
import uvicorn
from fastapi.testclient import TestClient

from eponine import main
from eponine.app import MAX_BODY, create_app
from eponine.push import Pusher
from eponine.store import Store, VANISHED_AFTER
from test_apns import TOKEN, FakeApple, sender
from test_server import Clock, World, connect, make_key, question, send_queue, world  # noqa: F401
from test_streams import Server, server  # noqa: F401

DAY = 86400


def test_a_request_that_hides_its_size_is_stopped_at_the_limit(tmp_path: Path) -> None:
    app = create_app(tmp_path / 'b.sqlite3')
    read, sent = 0, []

    async def receive() -> dict[str, Any]:
        nonlocal read
        read += 1
        return {'type': 'http.request', 'body': b' ' * 65536, 'more_body': read < 400}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': 'POST', 'scheme': 'http',
             'path': '/v1/signin', 'raw_path': b'/v1/signin', 'query_string': b'', 'client': ('192.0.2.1', 1),
             'server': ('h', 80), 'headers': [(b'host', b'h'), (b'content-type', b'application/json'),
                                               (b'transfer-encoding', b'chunked')]}
    # In a thread of its own: Playwright leaves a loop running in this one.
    asking = threading.Thread(target=lambda: asyncio.run(app(scope, receive, send)))
    asking.start()
    asking.join(timeout=10)
    assert sent[0]['status'] == 413
    assert read * 65536 <= MAX_BODY + 2 * 65536, 'not read to the end first'


def test_a_request_that_says_it_is_too_large_is_refused(world: World) -> None:  # noqa: F811
    answer = world.http.post('/v1/signin', content=b' ' * (MAX_BODY + 1), headers={'Content-Type': 'application/json'})
    assert answer.status_code == 413 and answer.json() == {'detail': 'request too large'}


def test_a_session_that_vanished_is_ended_then_deleted_with_what_it_left(world: World) -> None:  # noqa: F811
    store: Store = world.http.app.state.store  # type: ignore[attr-defined]
    target = connect(world)
    send_queue(world, target, question())
    store.first_notice('web:x', target, 'q1')
    store._run('INSERT INTO decision_deliveries (target_id, question_id) VALUES (?, 1)', (target,))
    world.clock.advance(VANISHED_AFTER - DAY)
    store.purge()
    assert store.target(target)['ended_at'] is None, 'a closed laptop is not a vanished session'
    world.clock.advance(2 * DAY)
    store.purge()
    assert store.target(target)['ended_at'] is not None
    # Heard from after all: it was only away.
    world.http.get(f'/v1/targets/{target}/responses', params={'wait': 0}, headers=world.as_('session'))
    assert store.target(target)['ended_at'] is None
    world.clock.advance(31 * DAY)
    store.purge()
    assert store.target(target) is None
    assert store._all('SELECT * FROM push_notified') == [] and store._all('SELECT * FROM decision_deliveries') == []


def test_a_session_that_said_goodbye_stays_ended_through_a_request_still_open(world: World) -> None:  # noqa: F811
    store: Store = world.http.app.state.store  # type: ignore[attr-defined]
    target = connect(world)
    world.http.post(f'/v1/targets/{target}/end', headers=world.as_('session'))
    world.clock.advance(60)
    world.http.get(f'/v1/targets/{target}/responses', params={'wait': 0}, headers=world.as_('session'))
    assert store.target(target)['ended_at'] is not None


def test_one_failed_cleanup_does_not_end_cleaning_up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                     caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setattr('eponine.app.PURGE_EVERY', 0.02)
    app = create_app(tmp_path / 'p.sqlite3')
    calls: list[int] = []

    def failing() -> int:
        calls.append(1)
        raise sqlite3.OperationalError('database is locked')

    monkeypatch.setattr(app.state.store, 'purge', failing)
    with TestClient(app):
        deadline = time.monotonic() + 5
        while len(calls) < 3 and time.monotonic() < deadline:
            time.sleep(0.02)
    assert len(calls) >= 3 and 'cleaning up failed' in caplog.text


def test_a_notification_that_fails_is_tried_again_until_it_arrives(tmp_path: Path) -> None:
    apple, later = FakeApple(), []
    pusher = Pusher(Store(':memory:'), send=lambda **_: None, apns=sender(apple),
                    later=lambda seconds, do: later.append((seconds, do)))
    app = create_app(tmp_path / 'n.sqlite3', now=Clock(), pusher=pusher)
    store: Store = app.state.store
    barry = store.add_person('barry')
    keys = {'session': make_key(store, barry, 'session', set(), 'desktop'),
            'phone': make_key(store, barry, 'client', {'see', 'answer'}, 'phone')}
    with TestClient(app) as http:
        world = World(http=http, clock=Clock(), keys=keys)  # noqa: F811
        http.put('/v1/push/apns', headers=world.as_('phone'), json={'deviceToken': TOKEN})
        target = connect(world)
        apple.answer = (503, 'ServiceUnavailable')
        send_queue(world, target, question('q1'), question('q2'))
        assert len(apple.sent) == 1 and len(later) == 1
        # q2 is gone by the time it is tried again: only q1 is told of.
        send_queue(world, target, question('q1'))
        apple.answer = (200, '')
        later.pop()[1]()
        assert apple.sent[-1]['body']['items'] == ['q1'] and later == []
        # It arrived, so nothing tells of it twice.
        send_queue(world, target, question('q1', ifUnanswered='blocked'))
        assert len(apple.sent) == 2
        # A service that stays down is not tried for ever.
        apple.answer = (503, 'ServiceUnavailable')
        send_queue(world, target, question('q1'), question('q3'))
        tries = 0
        while later:
            later.pop()[1]()
            tries += 1
        assert tries == 3


def test_a_stop_does_not_wait_for_pages_to_close(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    given: dict[str, Any] = {}
    monkeypatch.setattr('uvicorn.run', lambda app, **how: given.update(how, app=app))
    monkeypatch.setattr('eponine.is_free', lambda *_: True)
    assert main(['--db', str(tmp_path / 's.sqlite3'), 'serve', '--port', '7399']) == 0
    app = given.pop('app')
    with __import__('socket').socket() as probe:
        probe.bind(('127.0.0.1', 0))
        given['port'] = probe.getsockname()[1]
    running = uvicorn.Server(uvicorn.Config(app, **(given | {'log_level': 'critical'})))
    thread = threading.Thread(target=running.run, daemon=True)
    thread.start()
    while not running.started:
        time.sleep(0.02)
    held = Server(f"http://127.0.0.1:{given['port']}", app.state.store)
    opened = threading.Event()

    def listen() -> None:
        try:
            with httpx2.stream('GET', held.url + '/v1/events', headers=held.as_('phone'), timeout=20) as stream:
                for _ in stream.iter_lines():
                    opened.set()
        except httpx2.HTTPError:
            pass

    threading.Thread(target=listen, daemon=True).start()
    assert opened.wait(5)
    began = time.monotonic()
    running.should_exit = True
    thread.join(timeout=12)
    assert not thread.is_alive() and time.monotonic() - began < 8, 'inside the ten seconds Docker allows'


def test_a_backup_is_a_whole_copy_and_only_the_newest_are_kept(tmp_path: Path, capsys) -> None:
    db, folder = tmp_path / 'e.sqlite3', tmp_path / 'backups'
    store = Store(db)
    store.add_person('barry')
    for _ in range(4):
        assert main(['--db', str(db), 'backup', str(folder), '--keep', '2']) == 0
    kept = sorted(folder.glob('eponine-*.sqlite3'))
    assert len(kept) == 2 and list(folder.glob('*.part')) == []
    copy = sqlite3.connect(kept[-1])
    assert copy.execute('PRAGMA integrity_check').fetchone() == ('ok',)
    assert copy.execute('SELECT name FROM people').fetchall() == [('barry',)]
    copy.close()
    assert str(kept[-1]) in capsys.readouterr().out
    assert main(['--db', str(tmp_path / 'missing.sqlite3'), 'backup', str(folder)]) == 1
    assert not (tmp_path / 'missing.sqlite3').exists(), 'a wrong path makes no empty database'


def test_the_server_backs_itself_up_once_a_day(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr('eponine.app.PURGE_EVERY', 0.02)
    folder = tmp_path / 'backups'
    with TestClient(create_app(tmp_path / 'e.sqlite3', backups=folder)):
        deadline = time.monotonic() + 5
        while not list(folder.glob('eponine-*.sqlite3')) and time.monotonic() < deadline:
            time.sleep(0.02)
        time.sleep(0.3)
    assert len(list(folder.glob('eponine-*.sqlite3'))) == 1, 'one a day, however often it looks'


# -- a queue that can't be taken -------------------------------------------------------


def test_a_queue_that_fails_part_way_leaves_the_one_before_it(world: World) -> None:  # noqa: F811
    target = connect(world)
    send_queue(world, target, question(), question('q2', 'Which port?'))
    store: Store = world.http.app.state.store  # type: ignore[attr-defined]
    store._db.execute("CREATE TRIGGER disk_full BEFORE INSERT ON items WHEN NEW.id = 'q4'"
                      " BEGIN SELECT RAISE(ABORT, 'database or disk is full'); END")
    with pytest.raises(sqlite3.Error):
        store.replace_items(target, [question('q3', 'A new one'), question('q4', 'Another')])
    assert [item['id'] for item in store.items_of(target)] == ['q1', 'q2']

    # And the next one is taken as if nothing had happened.
    store._db.execute('DROP TRIGGER disk_full')
    send_queue(world, target, question('q3', 'A new one'))
    assert [item['id'] for item in store.items_of(target)] == ['q3']


def test_a_queue_naming_one_item_twice_is_refused_in_words(world: World) -> None:  # noqa: F811
    target = connect(world)
    send_queue(world, target, question())
    twice = world.http.put(f'/v1/targets/{target}/items', headers=world.as_('session'),
                           json={'items': [question('q2', 'One'), question('q2', 'Another')]})
    assert twice.status_code == 422 and 'q2' in twice.text
    store: Store = world.http.app.state.store  # type: ignore[attr-defined]
    assert [item['id'] for item in store.items_of(target)] == ['q1']
