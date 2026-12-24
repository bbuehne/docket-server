"""Sharing a project with a person or a team: what they see, what they may
answer, and what still waits for the owner."""

from __future__ import annotations

import json

from eponine.store import Store
from test_server import World, make_key, overhear, poll, question, send_queue, world  # noqa: F401

ROOT = 'C:\\work\\bookshelf'


def connect(world: World, session: str = 's1', root: str = ROOT) -> str:  # noqa: F811
    answer = world.http.post('/v1/targets', headers=world.as_('session'), json={
        'tool': 'cc-docket', 'session': session, 'name': 'bookshelf', 'cwd': root, 'root': root,
        'repoRoot': root, 'project': ROOT, 'machine': 'DESKTOP-1'})
    return answer.json()['target']


def share(world: World, **body):  # noqa: F811
    return world.http.post('/v1/shares', headers=world.as_('phone'),
                           json={'machine': 'DESKTOP-1', 'root': ROOT, **body})


def danas_targets(world: World) -> list[dict]:  # noqa: F811
    return world.http.get('/v1/targets', headers=world.as_('dana')).json()['targets']


def dana_answers(world: World, target: str, item: str = 'q1'):  # noqa: F811
    return world.http.post(f'/v1/targets/{target}/items/{item}/responses', headers=world.as_('dana'),
                           json={'action': 'answer', 'itemRevision': 1, 'client': "Dana's phone", 'choices': ['Spaces']})


def test_a_shared_project_is_seen_without_the_owners_machine_or_folders(world: World) -> None:  # noqa: F811
    target = connect(world)
    send_queue(world, target, question())
    assert danas_targets(world) == []
    assert share(world, person='dana').status_code == 200
    [seen] = danas_targets(world)
    assert seen['id'] == target and seen['owner'] == 'barry' and seen['access'] == 'see'
    assert seen['machine'] == 'barry' and seen['root'] == 'bookshelf' and seen['repoRoot'] is None
    assert 'DESKTOP-1' not in json.dumps(seen) and 'work' not in json.dumps(seen)
    assert seen['items'][0]['title'] == 'Tabs or spaces?', 'the full item'
    # To see is not to answer.
    assert dana_answers(world, target).status_code == 403
    # The owner's own view is unchanged.
    mine = world.http.get('/v1/targets', headers=world.as_('phone')).json()['targets'][0]
    assert mine['access'] == 'owner' and mine['machine'] == 'DESKTOP-1'


def test_an_answer_from_someone_shared_with_waits_for_the_owners_ok(world: World) -> None:  # noqa: F811
    target = connect(world)
    send_queue(world, target, question())
    share(world, person='dana', canAnswer=True)
    held = dana_answers(world, target).json()
    assert (held['state'], held['conflict'], held['person']) == ('review', 'shared', 'dana')
    assert held['reason'] == "dana answered: waiting for barry's OK."
    assert poll(world, target) == [], 'nothing reaches the session yet'
    # Barry sees it held; Dana can't send it on herself, only dismiss it.
    assert [one['id'] for one in world.http.get('/v1/review', headers=world.as_('phone')).json()['responses']] == [held['id']]
    assert world.http.post(f"/v1/responses/{held['id']}/resolve", headers=world.as_('dana'),
                           json={'decision': 'send'}).status_code == 403
    sent = world.http.post(f"/v1/responses/{held['id']}/resolve", headers=world.as_('phone'), json={'decision': 'send'})
    assert sent.status_code == 200
    [given] = poll(world, target)
    assert given['person'] == 'dana' and given['client'] == "Dana's phone", 'the session is told who answered'


def test_a_share_can_let_answers_straight_through(world: World) -> None:  # noqa: F811
    target = connect(world)
    send_queue(world, target, question())
    assert share(world, person='dana', straightThrough=True).status_code == 400, 'needs canAnswer'
    share(world, person='dana', canAnswer=True, straightThrough=True)
    assert dana_answers(world, target).json()['state'] == 'pending'
    assert poll(world, target)[0]['person'] == 'dana'


def test_a_team_share_reaches_its_members_and_ends_with_membership(world: World) -> None:  # noqa: F811
    store: Store = world.http.app.state.store  # type: ignore[attr-defined]
    target = connect(world)
    team = store.add_team('lighting')
    store.set_member(team, store.person_by_name('barry')['id'], is_admin=True)
    store.set_member(team, store.person_by_name('dana')['id'], is_admin=False)
    assert share(world, team=team).status_code == 200
    assert [one['id'] for one in danas_targets(world)] == [target]
    store.remove_member(team, store.person_by_name('dana')['id'])
    assert danas_targets(world) == []
    assert world.http.post(f'/v1/targets/{target}/items/q1/responses', headers=world.as_('dana'),
                           json={'action': 'answer', 'itemRevision': 1, 'client': 'x', 'choices': ['A']}).status_code == 404


def test_a_whole_project_is_shared_including_sessions_that_start_later(world: World) -> None:  # noqa: F811
    connect(world, 's1')
    share(world, person='dana')
    later = connect(world, 's2', root=ROOT + '\\.claude\\worktrees\\x')
    assert later in [one['id'] for one in danas_targets(world)]


def test_removing_a_share_ends_it_and_shares_are_listed_from_both_sides(world: World) -> None:  # noqa: F811
    target = connect(world)
    made = share(world, person='dana', canAnswer=True).json()
    given = world.http.get('/v1/shares', headers=world.as_('phone')).json()
    assert given['given'][0]['root'] == ROOT and given['given'][0]['person'] == 'dana'
    received = world.http.get('/v1/shares', headers=world.as_('dana')).json()['received']
    assert received[0]['project'] == 'bookshelf' and received[0]['root'] is None and received[0]['machine'] is None
    assert world.http.post(f"/v1/shares/{made['id']}/remove", headers=world.as_('phone')).status_code == 200
    assert danas_targets(world) == []
    assert world.http.get(f'/v1/targets/{target}/items', headers=world.as_('dana')).status_code in (404, 405)


def test_what_can_and_cannot_be_shared(world: World) -> None:  # noqa: F811
    connect(world)
    assert share(world, person='nobody').status_code == 404
    assert share(world, person='barry').status_code == 400
    assert share(world, person='dana', root='C:\\work\\other').status_code == 404
    assert share(world).status_code == 400, 'a person or a team'
    assert world.http.post('/v1/shares', headers=world.as_('dashboard'),
                           json={'machine': 'DESKTOP-1', 'root': ROOT, 'person': 'dana'}).status_code == 403


def test_a_session_key_of_someone_shared_with_cannot_act_as_the_session(world: World) -> None:  # noqa: F811
    store: Store = world.http.app.state.store  # type: ignore[attr-defined]
    target = connect(world)
    share(world, person='dana', canAnswer=True, straightThrough=True)
    world.keys['dana-session'] = make_key(store, store.person_by_name('dana')['id'], 'session', set(), 'dana pc')
    for method, path, body in (('put', f'/v1/targets/{target}/items', {'items': []}),
                               ('get', f'/v1/targets/{target}/responses?wait=0', None),
                               ('post', f'/v1/targets/{target}/end', None)):
        call = getattr(world.http, method)
        answer = call(path, headers=world.as_('dana-session'), **({'json': body} if body is not None else {}))
        assert answer.status_code == 404, path


def test_events_reach_whoever_a_project_is_shared_with(world: World) -> None:  # noqa: F811
    store: Store = world.http.app.state.store  # type: ignore[attr-defined]
    danas = overhear(world, store.person_by_name('dana')['id'])
    target = connect(world)
    send_queue(world, target, question())
    assert danas == [], 'nothing before a share'
    share(world, person='dana')
    connect(world)  # the session connects again
    send_queue(world, target, question(), question('q2'))
    names = []
    for message in danas:
        event, data = message.removesuffix('\n\n').split('\n')
        names.append(event.removeprefix('event: '))
        assert 'DESKTOP-1' not in data
    assert 'queue' in names and 'target' in names


def test_a_session_learns_its_owners_name_on_connecting(world: World) -> None:  # noqa: F811
    answer = world.http.post('/v1/targets', headers=world.as_('session'), json={
        'tool': 'cc-docket', 'session': 's9', 'name': 'n', 'cwd': 'c', 'root': 'r', 'machine': 'm'})
    assert answer.json()['person'] == 'barry'


def test_a_project_at_the_root_of_a_disk_is_shared_like_any_other(world: World) -> None:  # noqa: F811
    world.http.post('/v1/targets', headers=world.as_('session'), json={
        'tool': 'cc-docket', 'session': 's1', 'name': 'in a container', 'cwd': '/', 'root': '/',
        'machine': 'DESKTOP-1'}).raise_for_status()
    made = share(world, root='/', person='dana', canAnswer=True)
    assert made.status_code == 200 and made.json()['project'] == '/'
    [seen] = danas_targets(world)
    assert seen['project'] == '/'
    received = world.http.get('/v1/shares', headers=world.as_('dana'))
    assert [one['project'] for one in received.json()['received']] == ['/']
    connected = world.http.post('/v1/targets', headers=world.as_('session'), json={
        'tool': 'cc-docket', 'session': 's1', 'name': 'in a container', 'cwd': '/', 'root': '/', 'machine': 'DESKTOP-1'})
    send_queue(world, connected.json()['target'], question())


def test_straight_through_is_for_their_own_answers_not_the_owners(world: World) -> None:  # noqa: F811
    target = connect(world)
    send_queue(world, target, question())
    share(world, person='dana', canAnswer=True, straightThrough=True)
    held = world.http.post(f'/v1/targets/{target}/items/q1/responses', headers=world.as_('phone'), json={
        'action': 'answer', 'itemRevision': 7, 'client': 'phone', 'choices': ['Tabs']}).json()
    assert (held['state'], held['person']) == ('review', 'barry')
    for decision in ('send', 'dismiss'):
        assert world.http.post(f"/v1/responses/{held['id']}/resolve", headers=world.as_('dana'),
                               json={'decision': decision}).status_code == 403
    assert poll(world, target) == []
    # Her own, held the same way, is hers to send.
    hers = world.http.post(f'/v1/targets/{target}/items/q1/responses', headers=world.as_('dana'), json={
        'action': 'answer', 'itemRevision': 7, 'client': 'phone', 'choices': ['Spaces']}).json()
    assert hers['state'] == 'review'
    assert world.http.post(f"/v1/responses/{hers['id']}/resolve", headers=world.as_('dana'),
                           json={'decision': 'send'}).status_code == 200
    assert [one['person'] for one in poll(world, target)] == ['dana']
