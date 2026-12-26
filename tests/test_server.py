"""The server's behaviour, through its HTTP API, as a target and clients see it."""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import secrets
import time
from collections.abc import Iterator
from dataclasses import dataclass, field

import httpx2
import pytest
from fastapi.testclient import TestClient

from eponine.hub import as_sent
from eponine.api.sessions import REDELIVER_AFTER
from eponine.app import create_app
from eponine.store import Store


@dataclass
class Clock:
    at: float = 1_800_000_000.0

    def __call__(self) -> float:
        return self.at

    def advance(self, seconds: float) -> None:
        self.at += seconds


@dataclass
class World:
    http: TestClient
    clock: Clock
    keys: dict[str, str] = field(default_factory=dict)

    def as_(self, who: str) -> dict[str, str]:
        return {'Authorization': f'Bearer {self.keys[who]}'}


def run_coroutine(coroutine):
    """Runs a coroutine to its end on a thread of its own, so it works
    whether or not an event loop is already running here (Playwright's
    browser tests keep one running for the whole session)."""
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coroutine).result()


def make_key(store: Store, person_id: int, kind: str, scopes: set[str], label: str) -> str:
    secret = ('dks_' if kind == 'session' else 'dkc_') + secrets.token_urlsafe(16)
    store.add_key(person_id, label, kind, scopes, secret)
    return secret


@pytest.fixture
def world(tmp_path) -> Iterator[World]:
    clock = Clock()
    app = create_app(tmp_path / 'docket.sqlite3', now=clock)
    store: Store = app.state.store
    barry = store.add_person('barry')
    dana = store.add_person('dana')
    keys = {
        'session': make_key(store, barry, 'session', set(), "Barry's desktop"),
        'desktop': make_key(store, barry, 'client', {'see', 'answer'}, 'Desktop app'),
        'phone': make_key(store, barry, 'client', {'see', 'answer'}, 'phone'),
        'dashboard': make_key(store, barry, 'client', {'see'}, 'Dashboard'),
        'dana': make_key(store, dana, 'client', {'see', 'answer'}, "Dana's phone"),
    }
    with TestClient(app) as http:
        yield World(http=http, clock=clock, keys=keys)


def question(item_id: str = 'q1', title: str = 'Tabs or spaces?', status: str = 'open', **meta: object) -> dict:
    return {'id': item_id, 'kind': 'question', 'title': title, 'status': status,
            'content': {'options': ['Tabs', 'Spaces']}, 'meta': dict(meta)}


def connect(world: World, session: str = 'session-1') -> str:
    answer = world.http.post('/v1/targets', headers=world.as_('session'), json={
        'tool': 'cc-docket', 'session': session, 'name': 'bookshelf', 'cwd': 'C:\\work\\bookshelf',
        'root': 'C:\\work\\bookshelf', 'repoRoot': 'C:\\work\\bookshelf', 'machine': 'desktop'})
    assert answer.status_code == 200, answer.text
    return answer.json()['target']


def send_queue(world: World, target: str, *items: dict) -> None:
    answer = world.http.put(f'/v1/targets/{target}/items', headers=world.as_('session'), json={'items': list(items)})
    assert answer.status_code == 200, answer.text


def respond(world: World, target: str, item: str = 'q1', who: str = 'phone', revision: int = 1, **extra: object):
    body = {'action': 'answer', 'itemRevision': revision, 'client': who, 'choices': ['Spaces'], **extra}
    return world.http.post(f'/v1/targets/{target}/items/{item}/responses', headers=world.as_(who), json=body)


def poll(world: World, target: str, wait: float = 0) -> list[dict]:
    answer = world.http.get(f'/v1/targets/{target}/responses', params={'wait': wait}, headers=world.as_('session'))
    assert answer.status_code == 200, answer.text
    return answer.json()['responses']


def overhear(world: World, person_id: int) -> list[str]:
    """What a person's streams are sent from now on, as it is sent."""
    hub = world.http.app.state.hub  # type: ignore[attr-defined]
    heard: list[str] = []
    publish = hub.publish

    def listening(who: int, event: str, data: dict) -> None:
        if who == person_id:
            heard.append(as_sent(event, data))
        publish(who, event, data)

    hub.publish = listening
    return heard


def outcome(world: World, target: str, response: str, accepted: bool, **extra: object):
    return world.http.post(f'/v1/targets/{target}/responses/{response}/outcome', headers=world.as_('session'),
                           json={'accepted': accepted, **extra})


# -- who may do what ------------------------------------------------------------------


def test_every_call_but_health_needs_a_key_of_the_right_kind(world: World) -> None:
    from eponine.app import VERSION
    from eponine.schema import formats

    assert world.http.get('/v1/health').json() == {'ok': True, 'api': 1, 'version': VERSION, 'formats': formats(),
                                                            'takes': ['actions', 'decided', 'origin']}
    assert world.http.get('/v1/targets').status_code == 401
    assert world.http.get('/v1/targets', headers={'Authorization': 'Bearer dkc_nope'}).status_code == 401
    # A session key can't act as a client, nor a client as a session.
    assert world.http.get('/v1/targets', headers=world.as_('session')).status_code == 403
    assert world.http.post('/v1/targets', headers=world.as_('desktop'), json={}).status_code in (403, 422)
    target = connect(world)
    send_queue(world, target, question())
    # A dashboard can see, never answer.
    assert world.http.get('/v1/targets', headers=world.as_('dashboard')).status_code == 200
    assert respond(world, target, who='dashboard').status_code == 403


def test_a_person_sees_and_answers_only_their_own_targets(world: World) -> None:
    target = connect(world)
    send_queue(world, target, question())
    assert world.http.get('/v1/targets', headers=world.as_('dana')).json() == {'targets': []}
    # Someone else's target answers as missing, so nothing is learned about it.
    assert respond(world, target, who='dana').status_code == 404


def test_a_revoked_key_stops_working(world: World) -> None:
    store: Store = world.http.app.state.store  # type: ignore[attr-defined]
    phone = next(row['id'] for row in store.keys_of(1) if row['label'] == 'phone')
    assert world.http.get('/v1/targets', headers=world.as_('phone')).status_code == 200
    store.revoke_key(phone)
    assert world.http.get('/v1/targets', headers=world.as_('phone')).status_code == 401


def test_hostile_text_is_refused(world: World) -> None:
    target = connect(world)
    bad = world.http.put(f'/v1/targets/{target}/items', headers=world.as_('session'),
                         json={'items': [question(title='Tabs\u202eor spaces')]})
    assert bad.status_code == 422
    send_queue(world, target, question())
    assert respond(world, target, text='fine\x07').status_code == 422
    unknown = world.http.post(f'/v1/targets/{target}/items/q1/responses', headers=world.as_('phone'),
                              json={'action': 'answer', 'itemRevision': 1, 'client': 'phone', 'approve': True})
    assert unknown.status_code == 422


def test_a_tools_content_keeps_the_text_rules_all_the_way_down(world: World) -> None:
    target = connect(world)

    def sent(content: dict) -> int:
        item = {**question(), 'content': content}
        return world.http.put(f'/v1/targets/{target}/items', headers=world.as_('session'),
                              json={'items': [item]}).status_code

    def nested(depth: int) -> dict:
        value: object = 'end'
        for _ in range(depth):
            value = [value]
        return {'deep': value}

    assert sent({'context': 'Line one\nline two\tand a tab', 'steps': [{'n': 1, 'ok': True, 'none': None}]}) == 200
    assert sent({'options': ['Tabs', ['Spaces\u2066hidden']]}) == 422
    assert sent({'steps': [{'note': 'bell\x07'}]}) == 422
    assert sent({'bad\nkey': 'x'}) == 422
    # The content object is level 0; a value inside it, of any type, is one level down.
    assert sent(nested(7)) == 200
    assert sent(nested(8)) == 422
    connect_bad = world.http.post('/v1/targets', headers=world.as_('session'), json={
        'tool': 'cc docket', 'session': 's', 'name': 'n', 'cwd': 'c', 'root': 'r', 'machine': 'm'})
    assert connect_bad.status_code == 422


# -- answers reaching the session -----------------------------------------------------


def test_an_answer_waits_for_its_target_and_is_settled_by_it(world: World) -> None:
    target = connect(world)
    send_queue(world, target, question())
    listed = world.http.get('/v1/targets', headers=world.as_('desktop')).json()['targets']
    assert listed[0]['items'][0] == {**question(), 'revision': 1, 'response': None}

    made = respond(world, target).json()
    assert made['state'] == 'pending'
    # Stored until the target asks, then handed over once.
    given = poll(world, target)
    assert [one['id'] for one in given] == [made['id']]
    assert given[0]['body']['choices'] == ['Spaces']
    assert poll(world, target) == []

    assert outcome(world, target, made['id'], True, outcome='sent').json() == {'state': 'accepted'}
    # Reported twice, as after a redelivery: the first report stands.
    assert outcome(world, target, made['id'], False, reason='late').json() == {'state': 'accepted'}


def test_a_target_that_never_reports_is_offered_the_answer_again(world: World) -> None:
    target = connect(world)
    send_queue(world, target, question())
    made = respond(world, target).json()
    assert len(poll(world, target)) == 1
    world.clock.advance(REDELIVER_AFTER - 1)
    assert poll(world, target) == []
    world.clock.advance(2)
    assert [one['id'] for one in poll(world, target)] == [made['id']]


def test_an_answer_for_an_ended_session_waits_for_its_resume(world: World) -> None:
    target = connect(world)
    send_queue(world, target, question())
    assert world.http.post(f'/v1/targets/{target}/end', headers=world.as_('session')).status_code == 200
    made = respond(world, target).json()
    assert made['state'] == 'pending'
    # A resumed session keeps its id, so it reconnects as the same target.
    assert connect(world) == target
    assert [one['id'] for one in poll(world, target)] == [made['id']]


def test_a_held_request_returns_the_moment_an_answer_arrives(world: World, tmp_path) -> None:
    async def run() -> float:
        clock = Clock()
        app = create_app(tmp_path / 'live.sqlite3', now=clock)
        store: Store = app.state.store
        person = store.add_person('barry')
        session = make_key(store, person, 'session', set(), 'desktop')
        phone = make_key(store, person, 'client', {'see', 'answer'}, 'phone')
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(transport=transport, base_url='http://test') as http:
            as_session = {'Authorization': f'Bearer {session}'}
            target = (await http.post('/v1/targets', headers=as_session, json={
                'tool': 'cc-docket', 'session': 's', 'name': 'n', 'cwd': 'c', 'root': 'r', 'machine': 'm'})).json()['target']
            await http.put(f'/v1/targets/{target}/items', headers=as_session, json={'items': [question()]})
            began = time.monotonic()
            waiting = asyncio.create_task(http.get(f'/v1/targets/{target}/responses', params={'wait': 20},
                                                   headers=as_session))
            await asyncio.sleep(0.2)
            await http.post(f'/v1/targets/{target}/items/q1/responses', headers={'Authorization': f'Bearer {phone}'},
                            json={'action': 'answer', 'itemRevision': 1, 'client': 'phone', 'choices': ['Spaces']})
            got = await waiting
            assert len(got.json()['responses']) == 1
            return time.monotonic() - began

    took = run_coroutine(run())
    # Held for 0.2 s before the answer was sent, back well inside a second, not 20.
    assert took < 2


# -- nothing goes unreviewed ------------------------------------------------------------


def test_a_rejected_answer_is_held_for_review_and_can_go_as_a_follow_up(world: World) -> None:
    target = connect(world)
    send_queue(world, target, question())
    made = respond(world, target).json()
    poll(world, target)
    outcome(world, target, made['id'], False, reason='q1 is no longer queued: it was answered.')

    held = world.http.get('/v1/review', headers=world.as_('desktop')).json()['responses']
    assert [(one['id'], one['conflict'], one['reason']) for one in held] == [
        (made['id'], 'rejected', 'q1 is no longer queued: it was answered.')]

    resolved = world.http.post(f'/v1/responses/{made["id"]}/resolve', headers=world.as_('desktop'),
                               json={'decision': 'send'}).json()
    assert (resolved['state'], resolved['action']) == ('pending', 'followup')
    assert [one['action'] for one in poll(world, target)] == ['followup']


def test_a_second_answer_to_one_item_is_shown_beside_the_first(world: World) -> None:
    target = connect(world)
    send_queue(world, target, question())
    first = respond(world, target, who='phone').json()
    second = respond(world, target, who='desktop', choices=['Tabs']).json()
    assert (second['state'], second['conflict']) == ('review', 'pending')
    assert 'from phone' in second['reason']

    # Choosing the second sets the first aside, while it is still waiting.
    world.http.post(f'/v1/responses/{second["id"]}/resolve', headers=world.as_('desktop'), json={'decision': 'send'})
    given = poll(world, target)
    assert [one['id'] for one in given] == [second['id']]
    assert world.http.app.state.store.response(first['id'])['state'] == 'superseded'  # type: ignore[attr-defined]


def test_an_answer_already_with_the_session_cannot_be_replaced(world: World) -> None:
    target = connect(world)
    send_queue(world, target, question())
    respond(world, target, who='phone')
    poll(world, target)
    second = respond(world, target, who='desktop', choices=['Tabs']).json()
    assert world.http.post(f'/v1/responses/{second["id"]}/resolve', headers=world.as_('desktop'),
                           json={'decision': 'send'}).status_code == 409
    dismissed = world.http.post(f'/v1/responses/{second["id"]}/resolve', headers=world.as_('desktop'),
                                json={'decision': 'dismiss'}).json()
    assert dismissed['state'] == 'dismissed'


def test_an_item_changed_after_it_was_read_is_held(world: World) -> None:
    target = connect(world)
    send_queue(world, target, question())
    # A change to what an answer depends on counts the revision up; a change to
    # its priority does not.
    send_queue(world, target, question(priority='high'))
    assert world.http.get('/v1/targets', headers=world.as_('desktop')).json()['targets'][0]['items'][0]['revision'] == 1
    send_queue(world, target, question(title='Tabs, spaces or a mix?'))
    held = respond(world, target, revision=1).json()
    assert (held['state'], held['conflict']) == ('review', 'changed')
    # An answer made against the new version goes through: the held one is
    # already in front of the person, and can't be sent without their look.
    fresh = respond(world, target, who='desktop', revision=2).json()
    assert (fresh['state'], fresh['conflict']) == ('pending', None)


def test_an_answer_to_a_question_claude_moved_on_from_is_held_unless_the_person_says_otherwise(world: World) -> None:
    target = connect(world)
    send_queue(world, target, question(status='assumed', assumption='Tabs'))
    held = respond(world, target).json()
    assert (held['state'], held['conflict']) == ('review', 'moved_on')
    assert held['reason'] == 'Claude already moved on from q1, going with: Tabs.'

    # Sent knowingly as a correction, after review.
    resolved = world.http.post(f'/v1/responses/{held["id"]}/resolve', headers=world.as_('phone'),
                               json={'decision': 'send'}).json()
    assert (resolved['state'], resolved['asCorrection']) == ('pending', True)


def test_a_person_may_choose_to_send_moved_on_answers_as_corrections(world: World) -> None:
    target = connect(world)
    send_queue(world, target, question(status='assumed'))
    assert world.http.put('/v1/settings', headers=world.as_('phone'), json={'movedOn': 'correction'}).status_code == 200
    assert respond(world, target).json()['state'] == 'pending'


def test_an_answer_to_an_item_gone_from_the_queue_is_held(world: World) -> None:
    target = connect(world)
    send_queue(world, target)
    held = respond(world, target).json()
    assert (held['state'], held['conflict'], held['reason']) == ('review', 'gone', 'q1 is no longer in the queue.')


# -- clients hear changes as they happen --------------------------------------------------


def test_clients_hear_queue_and_answer_changes_as_they_happen(world: World, tmp_path) -> None:
    async def run() -> list[str]:
        app = create_app(tmp_path / 'events.sqlite3', now=Clock())
        store: Store = app.state.store
        person = store.add_person('barry')
        session = make_key(store, person, 'session', set(), 'desktop')
        phone = make_key(store, person, 'client', {'see', 'answer'}, 'phone')
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(transport=transport, base_url='http://test') as http:
            as_session = {'Authorization': f'Bearer {session}'}
            listening = asyncio.create_task(http.get('/v1/events', params={'maxSeconds': 1},
                                                     headers={'Authorization': f'Bearer {phone}'}))
            await asyncio.sleep(0.1)
            target = (await http.post('/v1/targets', headers=as_session, json={
                'tool': 'cc-docket', 'session': 's', 'name': 'n', 'cwd': 'c', 'root': 'r', 'machine': 'm'})).json()['target']
            await http.put(f'/v1/targets/{target}/items', headers=as_session, json={'items': [question()]})
            await http.post(f'/v1/targets/{target}/items/q1/responses', headers={'Authorization': f'Bearer {phone}'},
                            json={'action': 'answer', 'itemRevision': 1, 'client': 'phone', 'choices': ['Spaces']})
            text = (await listening).text
        return [line.removeprefix('event: ') for line in text.splitlines() if line.startswith('event: ')]

    assert run_coroutine(run()) == ['hello', 'target', 'queue', 'response']


# -- retention ------------------------------------------------------------------------------


def test_settled_answers_and_ended_sessions_go_after_the_projects_retention(world: World) -> None:
    store: Store = world.http.app.state.store  # type: ignore[attr-defined]
    target = connect(world)
    send_queue(world, target, question())
    made = respond(world, target).json()
    poll(world, target)
    outcome(world, target, made['id'], True)
    world.http.post(f'/v1/targets/{target}/end', headers=world.as_('session'))

    world.clock.advance(29 * 86400)
    store.purge()
    assert store.response(made['id']) is not None
    world.clock.advance(2 * 86400)
    store.purge()
    assert store.response(made['id']) is None
    assert store.target(target) is None


def test_a_project_can_keep_things_for_longer(world: World) -> None:
    store: Store = world.http.app.state.store  # type: ignore[attr-defined]
    store.set_retention(1, 'C:\\work\\bookshelf', 90)
    target = connect(world)
    send_queue(world, target, question())
    made = respond(world, target).json()
    poll(world, target)
    outcome(world, target, made['id'], True)
    world.clock.advance(60 * 86400)
    store.purge()
    assert store.response(made['id']) is not None


def test_a_target_says_which_project_it_is_in_and_retention_follows_it(world: World) -> None:
    store: Store = world.http.app.state.store  # type: ignore[attr-defined]
    # A session in a linked worktree: its repository folder is the worktree,
    # its project the main working tree's, as the shared rule says.
    answer = world.http.post('/v1/targets', headers=world.as_('session'), json={
        'tool': 'cc-docket', 'session': 'wt-1', 'name': 'x', 'cwd': 'C:\\work\\bookshelf\\.claude\\worktrees\\x',
        'root': 'C:\\work\\bookshelf\\.claude\\worktrees\\x', 'repoRoot': 'C:\\work\\bookshelf\\.claude\\worktrees\\x',
        'project': 'C:\\work\\bookshelf', 'machine': 'desktop'})
    target = answer.json()['target']
    listed = world.http.get('/v1/targets', headers=world.as_('phone')).json()['targets']
    assert [one['project'] for one in listed] == ['C:\\work\\bookshelf']

    # Retention set on the project, in another letter case, as Windows allows.
    store.set_retention(1, 'c:\\Work\\Bookshelf', 90)
    send_queue(world, target, question())
    made = respond(world, target).json()
    poll(world, target)
    outcome(world, target, made['id'], True)
    world.clock.advance(60 * 86400)
    store.purge()
    assert store.response(made['id']) is not None


def test_a_sender_without_a_project_still_has_one_by_its_folders(world: World) -> None:
    target = connect(world)
    listed = world.http.get('/v1/targets', headers=world.as_('phone')).json()['targets']
    assert listed[0]['id'] == target and listed[0]['project'] is None
    # Retention still finds it by its repository's folder, as before.
    store: Store = world.http.app.state.store  # type: ignore[attr-defined]
    assert store.retention_for(1, 'C:\\work\\bookshelf') == 30
    store.set_retention(1, 'C:\\work\\bookshelf', 45)
    assert store.retention_for(1, store.target(target)['repo_root']) == 45
    # Elsewhere than Windows, letter case is part of the name.
    store.set_retention(1, '/home/barry/Notes', 10)
    assert store.retention_for(1, '/home/barry/notes') == 30


def test_the_audit_log_records_who_answered_from_where(world: World) -> None:
    store: Store = world.http.app.state.store  # type: ignore[attr-defined]
    target = connect(world)
    send_queue(world, target, question())
    respond(world, target, who='phone')
    rows = store._all("SELECT action, key_id, detail FROM audit WHERE action = 'response.add'")
    assert len(rows) == 1
    assert json.loads(rows[0]['detail'])['client'] == 'phone'
    phone = next(row['id'] for row in store.keys_of(1) if row['label'] == 'phone')
    assert rows[0]['key_id'] == phone


def test_an_item_claude_moved_on_from_can_be_cleared(world: World) -> None:
    target = connect(world)
    send_queue(world, target, question('q1', status='assumed', assumption='Tabs'), question('q2'))
    kept = world.http.post(f'/v1/targets/{target}/items/q1/responses', headers=world.as_('phone'),
                           json={'action': 'keep', 'itemRevision': 1, 'client': 'phone'})
    assert kept.status_code == 200 and kept.json()['state'] == 'pending', 'no second look needed'
    assert [(one['item'], one['action']) for one in poll(world, target)] == [('q1', 'keep')]
    # Only a moved-on item can be cleared.
    refused = world.http.post(f'/v1/targets/{target}/items/q2/responses', headers=world.as_('phone'),
                              json={'action': 'keep', 'itemRevision': 1, 'client': 'phone'})
    assert refused.status_code == 400


def test_an_id_used_again_never_takes_an_answer_meant_for_the_old_question(world: World) -> None:
    target = connect(world)
    send_queue(world, target, question('q1', 'Delete the logs?'))
    send_queue(world, target)
    send_queue(world, target, question('q1', 'Delete the database?'))
    late = respond(world, target, revision=1).json()
    assert (late['state'], late['conflict']) == ('review', 'changed')
    # The very same question coming back is the same question: its answer stands.
    send_queue(world, target)
    send_queue(world, target, question('q1', 'Delete the database?'))
    assert world.http.get('/v1/targets', headers=world.as_('phone')).json()['targets'][0]['items'][0]['revision'] == 2
    send_queue(world, target)
    send_queue(world, target, question('q1', 'Delete the logs?'))
    assert world.http.get('/v1/targets', headers=world.as_('phone')).json()['targets'][0]['items'][0]['revision'] == 3
