"""Teams: an admin manages members and the team's default retention; nobody
sees anyone's sessions by being in a team."""

from __future__ import annotations

import pytest

from docket_server import main
from docket_server.store import DEFAULT_RETENTION_DAYS, Store
from test_server import World, make_key, world  # noqa: F401


@pytest.fixture
def team(world: World) -> int:  # noqa: F811
    store: Store = world.http.app.state.store  # type: ignore[attr-defined]
    team_id = store.add_team('lighting')
    store.set_member(team_id, store.person_by_name('barry')['id'], is_admin=True)
    return team_id


def teams(world: World, who: str = 'phone') -> list[dict]:  # noqa: F811
    answer = world.http.get('/v1/teams', headers=world.as_(who))
    assert answer.status_code == 200, answer.text
    return answer.json()['teams']


def test_an_admin_adds_and_removes_members(world: World, team: int) -> None:  # noqa: F811
    assert teams(world) == [{'id': team, 'name': 'lighting', 'retentionDays': None, 'admin': True,
                             'members': [{'name': 'barry', 'admin': True}]}]
    added = world.http.put(f'/v1/teams/{team}/members', headers=world.as_('phone'), json={'person': 'dana'})
    assert added.status_code == 200 and {'name': 'dana', 'admin': False} in added.json()['members']
    # Dana now sees the team, as a member, and nothing of Barry's sessions.
    danas = teams(world, 'dana')
    assert danas[0]['admin'] is False and [one['name'] for one in danas[0]['members']] == ['barry', 'dana']
    assert world.http.get('/v1/targets', headers=world.as_('dana')).json()['targets'] == []

    gone = world.http.post(f'/v1/teams/{team}/members/remove', headers=world.as_('phone'), json={'person': 'dana'})
    assert gone.status_code == 200 and teams(world, 'dana') == []


def test_a_member_cannot_manage_the_team_but_may_leave_it(world: World, team: int) -> None:  # noqa: F811
    store: Store = world.http.app.state.store  # type: ignore[attr-defined]
    store.set_member(team, store.person_by_name('dana')['id'], is_admin=False)
    for call in (lambda: world.http.put(f'/v1/teams/{team}/members', headers=world.as_('dana'), json={'person': 'dana', 'admin': True}),
                 lambda: world.http.put(f'/v1/teams/{team}/retention', headers=world.as_('dana'), json={'days': 365}),
                 lambda: world.http.post(f'/v1/teams/{team}/members/remove', headers=world.as_('dana'), json={'person': 'barry'})):
        assert call().status_code == 403
    left = world.http.post(f'/v1/teams/{team}/members/remove', headers=world.as_('dana'), json={'person': 'dana'})
    assert left.status_code == 200 and teams(world, 'dana') == []


def test_a_team_keeps_at_least_one_admin(world: World, team: int) -> None:  # noqa: F811
    assert world.http.put(f'/v1/teams/{team}/members', headers=world.as_('phone'),
                          json={'person': 'barry', 'admin': False}).status_code == 409
    assert world.http.post(f'/v1/teams/{team}/members/remove', headers=world.as_('phone'),
                           json={'person': 'barry'}).status_code == 409
    world.http.put(f'/v1/teams/{team}/members', headers=world.as_('phone'), json={'person': 'dana', 'admin': True})
    assert world.http.post(f'/v1/teams/{team}/members/remove', headers=world.as_('phone'),
                           json={'person': 'barry'}).status_code == 200


def test_a_team_one_is_not_in_is_not_there(world: World, team: int) -> None:  # noqa: F811
    assert world.http.put(f'/v1/teams/{team}/members', headers=world.as_('dana'), json={'person': 'dana'}).status_code == 404
    assert world.http.put('/v1/teams/999/retention', headers=world.as_('phone'), json={'days': 5}).status_code == 404
    assert world.http.put(f'/v1/teams/{team}/members', headers=world.as_('phone'),
                          json={'person': 'nobody'}).status_code == 404
    assert world.http.get('/v1/teams', headers=world.as_('dashboard')).status_code == 403


def test_retention_is_the_projects_else_the_longest_team_default_else_the_servers(world: World, team: int) -> None:  # noqa: F811
    store: Store = world.http.app.state.store  # type: ignore[attr-defined]
    barry = store.person_by_name('barry')['id']
    assert store.retention_for(barry, 'C:\\work\\x') == DEFAULT_RETENTION_DAYS
    assert world.http.put(f'/v1/teams/{team}/retention', headers=world.as_('phone'),
                          json={'days': 90}).json()['retentionDays'] == 90
    assert store.retention_for(barry, 'C:\\work\\x') == 90
    other = store.add_team('home')
    store.set_member(other, barry, is_admin=True)
    store.set_team_retention(other, 400)
    assert store.retention_for(barry, 'C:\\work\\x') == 400, 'the longest of his teams'
    store.set_retention(barry, 'C:\\work\\x', 7)
    assert store.retention_for(barry, 'C:\\work\\x') == 7, "a project's own setting wins"
    assert store.retention_for(store.person_by_name('dana')['id'], 'C:\\work\\x') == DEFAULT_RETENTION_DAYS


def test_the_operators_team_commands(tmp_path, capsys) -> None:
    db = str(tmp_path / 'db.sqlite3')
    for args in (['person', 'add', 'barry'], ['person', 'add', 'dana'], ['team', 'add', 'lighting'],
                 ['team', 'member', 'lighting', 'barry', '--admin'], ['team', 'member', 'lighting', 'dana'],
                 ['team', 'retention', 'lighting', '120']):
        assert main(['--db', db, *args]) == 0, args
    assert main(['--db', db, 'team', 'remove', 'lighting', 'barry']) == 1, 'the only admin'
    assert main(['--db', db, 'team', 'retention', 'lighting', 'forever']) == 1
    assert main(['--db', db, 'team', 'add', 'lighting']) == 1
    capsys.readouterr()
    assert main(['--db', db, 'team', 'list']) == 0
    assert capsys.readouterr().out.strip() == 'lighting: keeps 120 days; barry (admin), dana'
