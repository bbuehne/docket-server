"""The Discord notice for a stakeholder question: link only, to the project's
channel webhook, mentioning whom it is for. Nothing of the question goes, and
nothing is read back."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from eponine import main
from eponine.app import create_app
from eponine.discord import DiscordNotices, is_webhook, notice
from eponine.store import Store
from test_server import Clock, World, make_key

ROOT = 'C:\\work\\bookshelf'
HOOK = 'https://discord.com/api/webhooks/123456789012345678/' + 'a' * 68


class FakeDiscord:
    def __init__(self) -> None:
        self.posted: list[tuple[str, dict[str, Any]]] = []

    def post(self, url: str, body: dict[str, Any]) -> int:
        self.posted.append((url, body))
        return 204


@pytest.fixture
def setup(tmp_path) -> Iterator[tuple[World, FakeDiscord, Store]]:
    discord = FakeDiscord()
    app = create_app(tmp_path / 'd.sqlite3', now=Clock(), discord=DiscordNotices(post=discord.post))
    store: Store = app.state.store
    barry, dana = store.add_person('barry'), store.add_person('dana')
    keys = {'session': make_key(store, barry, 'session', set(), 'desktop'),
            'phone': make_key(store, barry, 'client', {'see', 'answer'}, 'phone'),
            'dana': make_key(store, dana, 'client', {'see', 'answer'}, "Dana's phone")}
    with TestClient(app) as http:
        world = World(http=http, clock=Clock(), keys=keys)
        target = http.post('/v1/targets', headers=world.as_('session'), json={
            'tool': 'cc-docket', 'session': 's1', 'name': 'bookshelf', 'cwd': ROOT, 'root': ROOT, 'project': ROOT,
            'machine': 'DESKTOP-1'}).json()['target']
        http.post('/v1/shares', headers=world.as_('phone'),
                  json={'machine': 'DESKTOP-1', 'root': ROOT, 'person': 'dana', 'stakeholder': True})
        world.keys['target'] = target
        yield world, discord, store


def settings(world: World, **body):
    return world.http.put(f"/v1/targets/{world.keys['target']}/stakeholder-settings", headers=world.as_('phone'),
                          json=body)


def ask_and_send(world: World) -> dict:
    asked = world.http.post(f"/v1/targets/{world.keys['target']}/stakeholder-questions", headers=world.as_('session'),
                            json={'title': 'Secret price table?', 'context': 'Numbers inside.', 'options': ['A', 'B']})
    return world.http.post(f"/v1/stakeholder-questions/{asked.json()['id']}/send", headers=world.as_('phone'),
                           json={}).json()


def test_only_a_discord_webhook_is_taken_and_it_is_never_shown_back(setup) -> None:
    world, _, _ = setup
    for wrong in ('https://example.com/api/webhooks/1/x', 'http://discord.com/api/webhooks/123456789012345678/' + 'a' * 68,
                  'https://discord.com.evil.example/api/webhooks/123456789012345678/' + 'a' * 68,
                  'https://169.254.169.254/latest'):
        assert settings(world, discordWebhook=wrong).status_code in (400, 422), wrong
    answer = settings(world, discordWebhook=HOOK)
    assert answer.status_code == 200 and answer.json()['discord'] is True
    assert HOOK not in answer.text and 'webhooks' not in answer.text
    assert settings(world, discordWebhook='').json()['discord'] is False, 'empty removes it'
    assert settings(world, discordWebhook=HOOK, approveEach=False).json()['approveEach'] is False
    assert settings(world).json()['discord'] is True, 'left out: kept'
    assert is_webhook('https://canary.discordapp.com/api/webhooks/123456789012345678/' + 'b' * 68)


def test_a_question_going_out_posts_a_link_only_notice_mentioning_its_stakeholders(setup) -> None:
    world, discord, store = setup
    ask_and_send(world)
    assert discord.posted == [], 'no webhook: nothing posted'

    settings(world, discordWebhook=HOOK)
    store.set_discord_id(2, '234567890123456789')
    sent = ask_and_send(world)
    [(url, body)] = discord.posted
    assert url == HOOK
    assert body['content'].startswith('<@234567890123456789> A stakeholder question about **bookshelf** from barry')
    assert body['content'].endswith(f"/docket#s{sent['id']}")
    assert 'Secret' not in body['content'] and 'Numbers' not in body['content'], 'no word of the question'
    assert body['allowed_mentions'] == {'parse': [], 'users': ['234567890123456789']}


def test_a_notice_mentions_no_one_else_and_shows_names_as_text() -> None:
    body = notice('@everyone *x*', 'bob <@1>', ['234567890123456789', 'not-an-id'], 'https://h/docket#s1')
    assert body['allowed_mentions'] == {'parse': [], 'users': ['234567890123456789']}
    assert '\\@everyone' in body['content'] and '\\*x\\*' in body['content'] and '\\<\\@1\\>' in body['content']


def test_the_settings_say_who_a_notice_cannot_mention(setup) -> None:
    world, _, store = setup
    assert settings(world).json()['unmentioned'] == ['dana']
    store.set_discord_id(2, '234567890123456789')
    assert settings(world).json()['unmentioned'] == []


def test_a_person_is_given_their_discord_id_by_command(tmp_path, capsys) -> None:
    db = str(tmp_path / 'c.sqlite3')
    Store(db).add_person('dana')
    assert main(['--db', db, 'person', 'discord', 'dana', 'not-a-number']) == 1
    assert 'Copy User ID' in capsys.readouterr().err
    assert main(['--db', db, 'person', 'discord', 'dana', '234567890123456789']) == 0
    assert Store(db).person_by_name('dana')['discord_id'] == '234567890123456789'
    assert main(['--db', db, 'person', 'discord', 'dana', 'none']) == 0
    assert Store(db).person_by_name('dana')['discord_id'] is None
