"""A person's keys, from the settings page: list, issue, revoke."""

from __future__ import annotations

from test_server import World, world  # noqa: F401


def keys(world: World, who: str = 'phone') -> list[dict]:  # noqa: F811
    answer = world.http.get('/v1/keys', headers=world.as_(who))
    assert answer.status_code == 200, answer.text
    return answer.json()['keys']


def issue(world: World, who: str = 'phone', **body):  # noqa: F811
    return world.http.post('/v1/keys', headers=world.as_(who), json=body)


def test_the_list_shows_a_persons_own_keys_and_which_is_this_one(world: World) -> None:  # noqa: F811
    listed = keys(world)
    assert {one['label'] for one in listed} == {"Barry's desktop", 'Desktop app', 'phone', 'Dashboard'}
    assert [one['label'] for one in listed if one['isThisKey']] == ['phone']
    assert all('hash' not in one and 'key' not in one for one in listed)
    assert "Dana's phone" not in {one['label'] for one in listed}


def test_only_a_key_that_sees_and_answers_manages_keys(world: World) -> None:  # noqa: F811
    assert world.http.get('/v1/keys', headers=world.as_('dashboard')).status_code == 403
    assert world.http.get('/v1/keys', headers=world.as_('session')).status_code == 403
    assert issue(world, 'dashboard', label='x', kind='client', scopes=['see']).status_code == 403


def test_a_key_issued_here_works_at_once_and_is_shown_only_this_once(world: World) -> None:  # noqa: F811
    answer = issue(world, label='Dashboard on the laptop', kind='client', scopes=['see'], expiresInDays=90)
    assert answer.status_code == 200, answer.text
    made = answer.json()
    assert made['key'].startswith('dkc_')
    assert made['issued']['scopes'] == ['see'] and not made['issued']['isThisKey']
    assert made['issued']['expiresAt'] == world.clock.at + 90 * 86400

    world.keys['laptop'] = made['key']
    assert world.http.get('/v1/targets', headers=world.as_('laptop')).status_code == 200
    # It can see, not answer, as issued.
    assert world.http.put('/v1/settings', headers=world.as_('laptop'), json={'movedOn': 'review'}).status_code == 403
    listed = next(one for one in keys(world) if one['id'] == made['issued']['id'])
    assert 'key' not in listed and listed['lastUsedAt'] is not None

    session = issue(world, label='Workstation, Claude Code', kind='session').json()
    assert session['key'].startswith('dks_') and session['issued']['scopes'] == []


def test_a_key_must_make_sense_to_be_issued(world: World) -> None:  # noqa: F811
    assert issue(world, label='x', kind='session', scopes=['see']).status_code == 400
    assert issue(world, label='x', kind='client', scopes=['answer']).status_code == 400
    assert issue(world, label='x', kind='client', scopes=[]).status_code == 400
    assert issue(world, label='x', kind='admin', scopes=['see']).status_code == 422
    assert issue(world, label='two\nlines', kind='client', scopes=['see']).status_code == 422
    assert issue(world, label='x', kind='client', scopes=['see'], expiresInDays=0).status_code == 422


def test_revoking_a_key_ends_it_and_only_ones_own(world: World) -> None:  # noqa: F811
    dashboard = next(one['id'] for one in keys(world) if one['label'] == 'Dashboard')
    assert world.http.post(f'/v1/keys/{dashboard}/revoke', headers=world.as_('phone')).json() == {'revoked': True}
    assert world.http.get('/v1/targets', headers=world.as_('dashboard')).status_code == 401
    assert next(one for one in keys(world) if one['id'] == dashboard)['revokedAt'] is not None
    # Again is harmless.
    assert world.http.post(f'/v1/keys/{dashboard}/revoke', headers=world.as_('phone')).status_code == 200

    danas = world.http.get('/v1/keys', headers=world.as_('dana')).json()['keys'][0]['id']
    assert world.http.post(f'/v1/keys/{danas}/revoke', headers=world.as_('phone')).status_code == 404
    assert world.http.get('/v1/targets', headers=world.as_('dana')).status_code == 200
    assert world.http.post('/v1/keys/99999/revoke', headers=world.as_('phone')).status_code == 404


def test_revoking_the_key_in_use_signs_it_out(world: World) -> None:  # noqa: F811
    mine = next(one['id'] for one in keys(world) if one['isThisKey'])
    assert world.http.post(f'/v1/keys/{mine}/revoke', headers=world.as_('phone')).status_code == 200
    assert world.http.get('/v1/keys', headers=world.as_('phone')).status_code == 401
