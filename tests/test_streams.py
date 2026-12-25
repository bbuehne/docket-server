"""What a dropped connection or a revoked key must not do: lose a decision, or
go on hearing about a docket. Against a real server, where connections drop."""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
import uvicorn

from eponine.api.signin import SIGN_IN_FAILURES
from eponine.app import create_app
from eponine.store import Store
from test_server import make_key, question


class Server:
    def __init__(self, url: str, store: Store) -> None:
        self.url, self.store = url, store
        barry = store.add_person('barry')
        self.keys = {'session': make_key(store, barry, 'session', set(), 'desktop'),
                     'phone': make_key(store, barry, 'client', {'see', 'answer'}, 'phone'),
                     'laptop': make_key(store, barry, 'client', {'see', 'answer'}, 'laptop')}

    def as_(self, who: str) -> dict[str, str]:
        return {'Authorization': f'Bearer {self.keys[who]}'}

    def call(self, method: str, path: str, who: str, **how: Any) -> httpx2.Response:
        return httpx2.request(method, self.url + path, headers=self.as_(who), timeout=15, **how)

    def key_id(self, label: str) -> int:
        return next(row['id'] for row in self.store.keys_of(1) if row['label'] == label)

    def connect(self) -> str:
        return self.call('POST', '/v1/targets', 'session', json={
            'tool': 'cc-docket', 'session': 's1', 'name': 'bookshelf', 'cwd': 'c', 'root': 'r',
            'machine': 'm'}).json()['target']

    def queue(self, target: str, *items: dict) -> None:
        self.call('PUT', f'/v1/targets/{target}/items', 'session', json={'items': list(items)}).raise_for_status()


@pytest.fixture
def server(tmp_path: Path) -> Iterator[Server]:
    app = create_app(tmp_path / 's.sqlite3')
    listener = socket.socket()  # Held until the server has it, so no other test is given its port.
    listener.bind(('127.0.0.1', 0))
    port = listener.getsockname()[1]
    running = uvicorn.Server(uvicorn.Config(app, log_level='warning'))
    thread = threading.Thread(target=running.run, args=([listener],), daemon=True)
    thread.start()
    while not running.started:
        time.sleep(0.02)
    yield Server(f'http://127.0.0.1:{port}', app.state.store)
    running.should_exit = running.force_exit = True
    thread.join(timeout=5)


@pytest.mark.parametrize('how', ['revoked', 'revoked by command', 'expired'])
def test_an_open_stream_ends_with_its_key_and_carries_nothing_after(server: Server, how: str) -> None:
    target = server.connect()
    heard: list[str] = []
    opened = threading.Event()

    def listen() -> None:
        with httpx2.stream('GET', server.url + '/v1/events', headers=server.as_('laptop'), timeout=15) as stream:
            for line in stream.iter_lines():
                heard.append(line)
                opened.set()

    listening = threading.Thread(target=listen, daemon=True)
    listening.start()
    assert opened.wait(5)
    server.queue(target, question('q1', 'Before'))
    deadline = time.monotonic() + 5
    while not any('Before' in line for line in heard) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert any('Before' in line for line in heard)

    key_id = server.key_id('laptop')
    if how == 'revoked':
        assert server.call('POST', f'/v1/keys/{key_id}/revoke', 'phone').status_code == 200
    elif how == 'revoked by command':
        server.store.revoke_key(key_id)  # as another process does: the server isn't told
    else:
        server.store._run('UPDATE keys SET expires_at = ? WHERE id = ?', (time.time() - 1, key_id))
    server.queue(target, question('q1', 'Before'), question('q2', 'After'))
    listening.join(timeout=5)
    assert not listening.is_alive(), 'the stream ended'
    assert not any('After' in line for line in heard)


def test_what_a_person_may_see_changing_ends_their_streams(server: Server) -> None:
    # Each client then connects again and reads everything afresh: the one way
    # it hears that a project is gone, or gets the items of a new one.
    dana = server.store.add_person('dana')
    server.keys['dana'] = make_key(server.store, dana, 'client', {'see', 'answer'}, "dana's phone")
    server.queue(server.connect(), question('q1'))
    team = server.store.add_team('Editors')
    server.store.set_member(team, 1, True)

    def ended_by(change: Any, who: str = 'dana') -> bool:
        opened = threading.Event()

        def listen() -> None:
            with httpx2.stream('GET', server.url + '/v1/events', headers=server.as_(who),
                               params={'maxSeconds': 30}, timeout=40) as stream:
                for _ in stream.iter_lines():
                    opened.set()

        listening = threading.Thread(target=listen, daemon=True)
        listening.start()
        assert opened.wait(5)
        answer = change()
        assert answer.status_code == 200, answer.text
        listening.join(timeout=2)
        return not listening.is_alive()

    def share(**body: Any) -> httpx2.Response:
        return server.call('POST', '/v1/shares', 'phone', json={'machine': 'm', 'root': 'r', **body})

    def sees() -> int:
        return len(server.call('GET', '/v1/targets', 'dana').json()['targets'])

    assert ended_by(lambda: share(person='dana')) and sees() == 1
    assert ended_by(lambda: share(person='dana', canAnswer=True)), 'what they may do changed'
    [made] = server.store.shares_given(1)
    assert ended_by(lambda: server.call('POST', f'/v1/shares/{made["id"]}/remove', 'phone')) and sees() == 0

    assert not ended_by(lambda: share(team=team), who='phone'), 'the owner sees what they did'
    member = {'person': 'dana'}
    assert ended_by(lambda: server.call('PUT', f'/v1/teams/{team}/members', 'phone', json=member)) and sees() == 1
    assert ended_by(lambda: server.call('POST', f'/v1/teams/{team}/members/remove', 'phone', json=member))
    assert sees() == 0


def test_a_waiting_session_whose_key_is_revoked_is_given_nothing(server: Server) -> None:
    target = server.connect()
    server.queue(target, question('q1'))
    got: list[httpx2.Response] = []
    waiting = threading.Thread(target=lambda: got.append(
        server.call('GET', f'/v1/targets/{target}/responses?wait=8', 'session')))
    waiting.start()
    time.sleep(0.4)
    server.store.revoke_key(server.key_id('desktop'))
    server.call('POST', f'/v1/targets/{target}/items/q1/responses', 'phone', json={
        'action': 'answer', 'itemRevision': 1, 'client': 'phone', 'choices': ['Tabs']}).raise_for_status()
    waiting.join(timeout=10)
    assert got[0].status_code == 401
    assert server.store.open_response_for(target, 'q1')['state'] == 'pending', 'still there for a session that may have it'


def test_a_decision_taken_by_a_dropped_connection_is_offered_again(server: Server,
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr('eponine.api.sessions.REDELIVER_AFTER', 1.0)
    dana = server.store.add_person('dana')
    target = server.connect()
    server.store.add_share(1, 'm', 'r', person_id=dana, stakeholder=True)
    asked = server.call('POST', f'/v1/targets/{target}/stakeholder-questions', 'session', json={'title': 'Round prices?'})
    number = asked.json()['id']
    server.call('POST', f'/v1/stakeholder-questions/{number}/send', 'phone', json={}).raise_for_status()
    with pytest.raises(httpx2.TimeoutException):
        httpx2.get(f'{server.url}/v1/targets/{target}/responses?wait=10', headers=server.as_('session'), timeout=0.5)
    server.call('POST', f'/v1/stakeholder-questions/{number}/decide', 'phone', json={'text': 'Yes'}).raise_for_status()

    def poll() -> list[dict]:
        return server.call('GET', f'/v1/targets/{target}/responses?wait=0', 'session').json()['decisions']

    time.sleep(1.2)
    assert [one['decision'] for one in poll()] == ['Yes'], 'the dropped connection did not use it up'
    time.sleep(1.2)
    assert [one['id'] for one in poll()] == [number], 'offered until the session says it has it'
    seen = server.call('POST', f'/v1/targets/{target}/decisions/seen', 'session', json={'ids': [number]})
    assert seen.json() == {'seen': 1}
    time.sleep(1.2)
    assert poll() == []


def test_a_proxy_on_this_machine_names_each_caller(server: Server) -> None:
    """Without --behind-proxy: the web server itself takes the address that a
    proxy on this machine forwards, so one caller's guesses don't lock out
    everyone who comes through it."""
    def guess(address: str, n: int) -> int:
        return httpx2.post(server.url + '/v1/signin', json={'name': f'{address}-{n}', 'password': 'wrong'},
                           headers={'X-Forwarded-For': f'198.51.100.{n}, {address}'}, timeout=15).status_code

    codes = [guess('203.0.113.7', n) for n in range(SIGN_IN_FAILURES + 1)]
    assert codes == [401] * SIGN_IN_FAILURES + [429]
    assert guess('203.0.113.8', 0) == 401
