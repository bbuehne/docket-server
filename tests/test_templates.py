"""Pages a tool made that their owner kept: templates, and their versions."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_havresac import ADDRESS, announce, new_id, PNG, send, SETTINGS, World, world  # noqa: F401

from eponine.havresac import digest
from eponine.havresac.app import create_app
from eponine.havresac.config import parse
from eponine.havresac.issuer import Issuer
from eponine.havresac.templates import VERSIONS
from test_havresac import described

PAGES = 'https://pages.example.com'


class Kept:
    """A person with a tool that makes pages, on a server that takes them."""

    def __init__(self, world: World, folder: Any) -> None:
        settings = parse(SETTINGS.replace('[sizes]', f'pages = "{PAGES}"\n[sizes]'))
        world.shelf.settings = settings
        app = create_app(folder, settings, Issuer('http://eponine', transport=world.to_eponine), now=lambda: world.at[0], shelf=world.shelf)
        self.world, self.files, self.pages = world, TestClient(app, base_url=ADDRESS), TestClient(app, base_url=PAGES)
        world.havresac = self.files
        world.files.http._transport.http = self.files  # type: ignore[attr-defined]
        self.tool, self.owner, self.other = world.key('sam'), world.key('sam', 'client'), world.key('robin', 'client')
        self.other_tool = world.key('robin')
        self.target = world.eponine.post('/v1/targets', headers=self.tool, json={
            'tool': 'cc-docket', 'session': 's', 'name': 'n', 'cwd': 'c', 'root': 'r', 'machine': 'm'}).json()['target']

    def ask(self, words: str, **page: Any) -> str:
        """A question with a picture and a page the tool made."""
        html = f'<!doctype html><p>{words}</p>'.encode()
        bundle = new_id()
        announce(self.world, self.tool, bundle, described(PNG), described(html, 'text/html', 'Page')).raise_for_status()
        send(self.world, self.tool, bundle, PNG)
        send(self.world, self.tool, bundle, html, 1)
        self.show(bundle, {'size': len(html), 'digest': digest.of_bytes(html)[0], **page})
        return bundle

    def show(self, bundle: str, page: dict[str, Any]) -> None:
        self.world.eponine.put(f'/v1/targets/{self.target}/items', headers=self.tool, json={'items': [
            {'id': 'q1', 'kind': 'question', 'title': 'Which?', 'status': 'open', 'meta': {}, 'content': {'files': {
                'bundle': bundle, 'digest': digest.METHOD, 'page': page,
                'items': [{'label': 'One', 'type': 'image/png', 'size': len(PNG), 'digest': digest.of_bytes(PNG)[0]}]}}}]}).raise_for_status()

    def keep(self, name: str | None = None, who: dict[str, str] | None = None, **more: Any) -> Any:
        body = {'target': self.target, 'item': 'q1', **({'name': name} if name else {}), **more}
        return self.world.eponine.post('/v1/files/templates', headers=who or self.owner, json=body)

    def listed(self, who: dict[str, str] | None = None) -> list[dict[str, Any]]:
        return self.files.get('/v1/templates', headers=who or self.tool).json()['templates']

    def manage(self) -> dict[str, str]:
        sent = self.world.eponine.get('/docket/files', headers={'Cookie': f"docket_key={self.owner['Authorization'][7:]}"}, follow_redirects=False)
        return {'Authorization': f"Bearer {sent.headers['location'].partition('#')[2]}"}

    def framed(self, template: str, digest_of: str, who: dict[str, str] | None = None) -> Any:
        ticket = self.world.ticket(who or self.owner, self.target).json()['ticket']
        return self.pages.get(f'/made/template/{template}/{digest_of}', params={'t': ticket})


@pytest.fixture
def kept(world: World, tmp_path: Any) -> Kept:  # noqa: F811
    return Kept(world, tmp_path / 'kept')


def test_only_its_owner_keeps_a_page_and_it_outlasts_its_question(kept: Kept) -> None:
    bundle = kept.ask('First')
    assert kept.keep('Mine', kept.other).status_code == 404
    assert kept.keep('Mine', kept.tool).status_code == 403, 'a tool proposes, and keeps nothing itself'
    assert kept.keep().status_code == 400
    made = kept.keep('Colours', about='Trying colours on a room').json()
    [listed] = kept.listed()
    assert (listed['name'], listed['about'], listed['id']) == ('Colours', 'Trying colours on a room', made['id'])
    assert kept.listed(kept.other_tool) == []
    assert kept.keep('colours').status_code == 409, 'one name, one template'

    # The question goes, and its files; the template stays, and is used by another.
    kept.world.shelf.remove(bundle, 'due')
    other = new_id()
    announce(kept.world, kept.tool, other, described(PNG)).raise_for_status()
    kept.show(other, {'size': listed['size'], 'digest': listed['digest'], 'template': listed['id']})
    kept.world.shelf.tidy()
    shown = kept.framed(listed['id'], listed['digest'])
    assert b'First' in shown.content
    assert shown.headers['content-security-policy'].startswith('sandbox allow-scripts; ')
    assert kept.keep('Again').status_code == 404, 'one that is kept already is no new page'


def test_a_new_version_is_used_when_its_owner_says_so_and_the_one_before_is_there(kept: Kept) -> None:
    kept.ask('First')
    first = kept.keep('Colours').json()
    source = kept.files.get(f"/v1/templates/{first['id']}/page", headers=kept.tool)
    assert b'First' in source.content and source.headers['content-type'].startswith('text/plain')
    assert kept.files.get(f"/v1/templates/{first['id']}/page", headers=kept.other_tool).status_code == 404

    kept.ask('Second', changes=first['id'])
    assert kept.listed()[0]['digest'] == first['digest'], 'proposed only'
    second = kept.keep().json()
    assert second['id'] == first['id'] and kept.listed()[0]['digest'] == second['digest'] != first['digest']
    assert b'First' in kept.framed(first['id'], first['digest']).content, 'a question asked with it still shows it'

    path, manage = f"/v1/stored/templates/{first['id']}", kept.manage()
    [mine] = kept.files.get('/v1/stored', headers=manage).json()['templates']
    assert [one['number'] for one in mine['versions']] == [2, 1] and mine['version'] == 2
    assert kept.files.post(path, headers=manage, json={'version': 1, 'name': 'Rooms'}).json()['digest'] == first['digest']
    assert kept.listed()[0]['name'] == 'Rooms'
    assert kept.files.post(path, headers=manage, json={'version': 7}).status_code == 404
    assert kept.files.post(path, headers=kept.tool, json={'version': 2}).status_code in (401, 403)
    assert kept.files.delete(path, headers=manage).json() == {'gone': True}
    assert kept.listed() == [] and kept.framed(first['id'], first['digest']).status_code == 404
    assert not (kept.world.shelf.folder / 'templates' / first['id']).exists()
    assert kept.keep().status_code == 404, 'there is nothing left to change'


def test_a_template_opens_for_its_own_owners_questions_only(kept: Kept) -> None:
    kept.ask('First')
    made = kept.keep('Colours').json()
    robins = kept.world.eponine.post('/v1/targets', headers=kept.other_tool, json={
        'tool': 'cc-docket', 'session': 'r', 'name': 'n', 'cwd': 'c', 'root': 'r', 'machine': 'm'}).json()['target']
    kept.target = robins
    kept.tool, kept.owner = kept.other_tool, kept.other
    kept.ask('Theirs', changes=made['id'])
    assert kept.framed(made['id'], made['digest']).status_code == 404
    assert kept.keep().status_code == 404, "nobody changes someone else's"


def test_only_so_many_versions_are_kept(kept: Kept) -> None:
    kept.ask('0')
    made = kept.keep('Colours').json()
    for number in range(1, VERSIONS + 2):
        kept.ask(str(number), changes=made['id'])
        kept.keep().raise_for_status()
    [mine] = kept.files.get('/v1/stored', headers=kept.manage()).json()['templates']
    assert [one['number'] for one in mine['versions']] == list(range(VERSIONS + 2, 2, -1))
    assert len(list((kept.world.shelf.folder / 'templates' / made['id']).iterdir())) == VERSIONS


def test_a_kept_page_does_not_wait_for_the_owner_to_look_at_it(kept: Kept) -> None:
    kept.world.eponine.post('/v1/shares', headers=kept.owner, json={'machine': 'm', 'root': 'r', 'person': 'robin', 'stakeholder': True})
    kept.world.eponine.put(f'/v1/targets/{kept.target}/stakeholder-settings', headers=kept.owner, json={'approveEach': False, 'showNewPages': True})

    def propose(labels: list[dict[str, Any]], **page: Any) -> Any:
        return kept.world.eponine.post(f'/v1/targets/{kept.target}/stakeholder-questions', headers=kept.tool, json={
            'title': 'Which?', 'files': {'bundle': 'a' * 32, 'digest': digest.METHOD, 'items': labels,
                                         'page': {'size': 10, 'digest': 'b' * 64, **page}}})

    file = {'label': 'One', 'type': 'image/png', 'size': 9, 'digest': 'a' * 64}
    assert propose([file]).json()['state'] == 'draft'
    assert propose([file], template='c' * 32).json()['state'] == 'out'
    assert propose([{'label': 'One'}], template='c' * 32).status_code == 422
