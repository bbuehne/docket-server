"""Who is calling, and how often: limits that a caller can't talk their way
round, and that can't be turned on somebody else. And two things at once."""

from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from eponine.access import AccessGate
from eponine.api.server import OPEN_PER_MINUTE
from eponine.api.signin import SIGN_IN_FAILURES
from eponine.app import create_app
from eponine.hub import Hub
from eponine.store import Store
from test_server import World, connect, outcome, poll, question, respond, send_queue, world  # noqa: F401
from test_sharing import connect as connect_shared
from test_sharing import share

PASSWORD = 'correct horse battery'


def serving(tmp_path: Path, **how) -> TestClient:
    app = create_app(tmp_path / 'l.sqlite3', behind_proxy=True, **how)
    store: Store = app.state.store
    store.set_password(store.add_person('barry'), PASSWORD)
    return TestClient(app)


def start_codes(http: TestClient, headers) -> list[int]:
    return [http.post('/v1/device', headers=headers(n), json={'label': 'x'}).status_code
            for n in range(OPEN_PER_MINUTE + 5)]


def sign_in(http: TestClient, address: str, password: str) -> int:
    return http.post('/v1/signin', headers={'x-forwarded-for': address},
                     json={'name': 'barry', 'password': password}).status_code


def test_a_caller_cant_name_its_own_address_through_a_proxy(tmp_path: Path) -> None:
    http = serving(tmp_path)
    # What the caller wrote comes first; the proxy adds where it really came from.
    assert 429 in start_codes(http, lambda n: {'x-forwarded-for': f'198.51.100.{n}, 203.0.113.9'})
    # Cloudflare's header means nothing where there is no Cloudflare.
    assert 429 in start_codes(http, lambda n: {'x-forwarded-for': '203.0.113.10', 'cf-connecting-ip': f'198.51.100.{n}'})


@pytest.mark.parametrize('how', [{'cloudflare': True}, {'access': AccessGate('acme', 'aud', keys=lambda _: None)}])
def test_behind_cloudflare_its_header_names_the_caller(tmp_path: Path, how) -> None:
    http = serving(tmp_path, **how)
    same_proxy = {'x-forwarded-for': '10.0.0.1'}
    assert 429 not in start_codes(http, lambda n: {**same_proxy, 'cf-connecting-ip': f'198.51.100.{n}'})
    assert 429 in start_codes(http, lambda n: {**same_proxy, 'cf-connecting-ip': '203.0.113.9'})


def test_one_household_of_ipv6_addresses_is_one_caller(tmp_path: Path) -> None:
    http = serving(tmp_path)
    assert 429 in start_codes(http, lambda n: {'x-forwarded-for': f'2001:db8:1:2::{n:x}'})
    assert 429 not in start_codes(http, lambda n: {'x-forwarded-for': f'2001:db8:{n:x}::1'})


def test_wrong_guesses_elsewhere_dont_lock_a_person_out(tmp_path: Path) -> None:
    http = serving(tmp_path)
    assert sign_in(http, '203.0.113.1', PASSWORD) == 200
    assert [sign_in(http, '198.51.100.1', 'wrong') for _ in range(SIGN_IN_FAILURES + 1)][-1] == 429
    assert sign_in(http, '203.0.113.2', PASSWORD) == 200, 'from an address never seen before too'
    # Many addresses guessing at one name are stopped together...
    codes = [sign_in(http, f'198.51.{n // 200}.{n % 200}', 'wrong') for n in range(100)]
    assert codes[-1] == 429
    # ...but not where its person has signed in before.
    assert sign_in(http, '203.0.113.1', PASSWORD) == 200


def test_two_answers_at_once_are_not_both_sent(world: World, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    store: Store = world.http.app.state.store  # type: ignore[attr-defined]
    target = connect(world)
    send_queue(world, target, question())
    looked = store.open_response_for

    def slowly(*what):
        found = looked(*what)
        time.sleep(0.2)
        return found

    monkeypatch.setattr(store, 'open_response_for', slowly)
    got: list[str] = []
    both = [threading.Thread(target=lambda: got.append(respond(world, target).json()['state'])) for _ in range(2)]
    for one in both:
        one.start()
    for one in both:
        one.join()
    assert sorted(got) == ['pending', 'review']


def test_a_wake_between_looking_and_waiting_is_not_missed() -> None:
    async def session() -> float:
        hub = Hub()
        with hub.listening('t1') as woken:
            # It looked and found nothing; an answer comes, from another thread.
            other = threading.Thread(target=lambda: hub.wake_target('t1'))
            other.start()
            other.join()
            began = time.monotonic()
            await woken(3)
            return time.monotonic() - began

    waited: list[float] = []
    thread = threading.Thread(target=lambda: waited.append(asyncio.run(session())))
    thread.start()
    thread.join(timeout=5)
    assert waited[0] < 1


def test_a_page_too_far_behind_is_cut_off_so_it_reads_everything_again() -> None:
    async def page() -> tuple[int, bool]:
        hub = Hub()
        stream = hub.subscribe(1)
        for n in range(hub.BACKLOG + 5):
            hub.publish(1, 'stakeholder', {'id': n})
        await asyncio.sleep(0.05)
        read = 0
        while (message := await asyncio.wait_for(stream.get(), 1)) is not None:
            read += 1
            assert 'stakeholder' in message
        return read, hub.publish(1, 'stakeholder', {'id': 1}) is None

    out: list[tuple[int, bool]] = []
    thread = threading.Thread(target=lambda: out.append(asyncio.run(page())))
    thread.start()
    thread.join(timeout=10)
    assert out and out[0][0] <= Hub.BACKLOG


def test_sharing_again_changes_the_share_instead_of_adding_one(world: World) -> None:  # noqa: F811
    connect_shared(world)
    first = share(world, person='dana').json()
    again = share(world, person='dana', canAnswer=True).json()
    assert again['id'] == first['id'] and again['canAnswer'] is True
    assert share(world, person='dana').json()['canAnswer'] is False, 'it can be narrowed too'
    # Being a stakeholder is another thing, and doesn't replace it.
    assert share(world, person='dana', stakeholder=True).json()['id'] != first['id']
    assert len(world.http.get('/v1/shares', headers=world.as_('phone')).json()['given']) == 2


def test_the_server_serves_no_pages_about_itself(world: World) -> None:  # noqa: F811
    assert {world.http.get(path).status_code for path in ('/docs', '/redoc', '/openapi.json')} == {404}


def test_a_number_too_large_for_the_database_is_refused_in_words(world: World) -> None:  # noqa: F811
    target = connect(world)
    send_queue(world, target, question())
    assert respond(world, target, revision=2 ** 70).status_code == 422
    assert world.http.post(f'/v1/keys/{2 ** 70}/revoke', headers=world.as_('phone')).status_code == 422


def test_an_answer_is_told_of_before_its_session_has_it(world: World, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    target = connect(world)
    send_queue(world, target, question())
    hub = world.http.app.state.hub  # type: ignore[attr-defined]
    happened: list[str] = []
    publish = hub.publish
    monkeypatch.setattr(hub, 'publish', lambda who, event, data: (happened.append(event), publish(who, event, data)))
    monkeypatch.setattr(hub, 'wake_target', lambda which: happened.append('woken'))
    assert respond(world, target).status_code == 200
    assert happened == ['response', 'woken']


def test_an_answer_dismissed_a_moment_ago_is_not_sent(world: World, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """One device presses Send, another Dismiss: whichever is second is told."""
    target = connect(world)
    send_queue(world, target, question())
    held = respond(world, target, revision=9).json()
    store = world.http.app.state.store  # type: ignore[attr-defined]
    sender = store.response_sender

    def dismissed_meanwhile(response_id: str) -> int | None:
        store.settle(response_id, 'dismissed', only_from=('review',))
        return sender(response_id)

    monkeypatch.setattr(store, 'response_sender', dismissed_meanwhile)
    sent = world.http.post(f"/v1/responses/{held['id']}/resolve", headers=world.as_('phone'), json={'decision': 'send'})
    assert sent.status_code == 409 and 'dismissed' in sent.json()['detail']
    assert poll(world, target) == [] and store.response(held['id'])['state'] == 'dismissed'


def test_a_rejected_answer_waits_for_the_person_however_long(world: World) -> None:  # noqa: F811
    target = connect(world)
    send_queue(world, target, question())
    sent = respond(world, target).json()
    poll(world, target)
    outcome(world, target, sent['id'], accepted=False, reason='Too late.')
    store = world.http.app.state.store  # type: ignore[attr-defined]
    for _ in range(4):
        world.clock.advance(20 * 86400)
        poll(world, target)
        store.purge()
    [waiting] = world.http.get('/v1/review', headers=world.as_('phone')).json()['responses']
    assert waiting['id'] == sent['id'] and waiting['settledAt'] is None
