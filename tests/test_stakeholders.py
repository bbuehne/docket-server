"""Stakeholder questions: a session proposes, the owner sends (or the project's
standing approval does), stakeholders answer on the page, the owner decides,
and the decision reaches the project's sessions. A stakeholder sees nothing
else of the project, and their words never reach a session on their own."""

from __future__ import annotations

from test_server import World, poll, question, send_queue, world  # noqa: F401

ROOT = 'C:\\work\\bookshelf'


def connect(world: World, session: str = 's1') -> dict:  # noqa: F811
    answer = world.http.post('/v1/targets', headers=world.as_('session'), json={
        'tool': 'cc-docket', 'session': session, 'name': 'bookshelf', 'cwd': ROOT, 'root': ROOT,
        'project': ROOT, 'machine': 'DESKTOP-1'})
    assert answer.status_code == 200, answer.text
    return answer.json()


def make_stakeholder(world: World, who: str = 'dana'):  # noqa: F811
    return world.http.post('/v1/shares', headers=world.as_('phone'),
                           json={'machine': 'DESKTOP-1', 'root': ROOT, 'person': who, 'stakeholder': True})


def propose(world: World, target: str, **body):  # noqa: F811
    return world.http.post(f'/v1/targets/{target}/stakeholder-questions', headers=world.as_('session'),
                           json={'title': 'Should prices round to 5?', 'context': 'Nothing is built on them yet.',
                                 'options': ['Yes', 'No'], 'recommend': 'Yes', **body})


def listed(world: World, who: str) -> list[dict]:  # noqa: F811
    return world.http.get('/v1/stakeholder-questions', headers=world.as_(who)).json()['questions']


def test_a_stakeholder_sees_only_the_projects_stakeholder_questions(world: World) -> None:  # noqa: F811
    target = connect(world)['target']
    send_queue(world, target, question())
    assert make_stakeholder(world).status_code == 200
    # Nothing of the project's sessions or items.
    assert world.http.get('/v1/targets', headers=world.as_('dana')).json()['targets'] == []
    assert world.http.post(f'/v1/targets/{target}/items/q1/responses', headers=world.as_('dana'), json={
        'action': 'answer', 'itemRevision': 1, 'client': 'x', 'choices': ['Spaces']}).status_code == 404
    # A stakeholder share answers nothing else.
    both = world.http.post('/v1/shares', headers=world.as_('phone'), json={
        'machine': 'DESKTOP-1', 'root': ROOT, 'person': 'dana', 'stakeholder': True, 'canAnswer': True})
    assert both.status_code == 400
    received = world.http.get('/v1/shares', headers=world.as_('dana')).json()['received']
    assert [(one['stakeholder'], one['project'], one['root']) for one in received] == [(True, 'bookshelf', None)]


def test_a_question_waits_for_the_owner_then_goes_out_and_answers_come_back_to_them(world: World) -> None:  # noqa: F811
    target = connect(world)['target']
    make_stakeholder(world)
    draft = propose(world, target).json()
    assert draft['state'] == 'draft' and draft['mine'] is True, 'a session acts for its owner'
    assert listed(world, 'dana') == [], 'a draft is not out'
    [own] = listed(world, 'phone')
    assert own['mine'] and own['state'] == 'draft' and own['root'] == ROOT

    sent = world.http.post(f"/v1/stakeholder-questions/{draft['id']}/send", headers=world.as_('phone'),
                           json={'title': 'Should prices round to 5 credits?'}).json()
    assert sent['state'] == 'out' and sent['to'] == ['dana'] and sent['title'] == 'Should prices round to 5 credits?'
    [theirs] = listed(world, 'dana')
    assert theirs['mine'] is False and theirs['root'] is None and theirs['machine'] is None and theirs['to'] == []
    assert theirs['owner'] == 'barry' and theirs['project'] == 'bookshelf'

    answer = world.http.post(f"/v1/stakeholder-questions/{draft['id']}/answer", headers=world.as_('dana'),
                             json={'choice': 'No', 'text': 'Players like exact numbers.'})
    assert answer.status_code == 200 and answer.json()['answers'][0]['person'] == 'dana'
    assert world.http.post(f"/v1/stakeholder-questions/{draft['id']}/answer", headers=world.as_('dana'),
                           json={'choice': 'Maybe'}).status_code == 400, 'only the options, or words'
    # Nothing reaches the session: the answer is the owner's to weigh.
    reply = world.http.get(f'/v1/targets/{target}/responses', params={'wait': 0}, headers=world.as_('session')).json()
    assert reply['responses'] == [] and reply['decisions'] == []
    [own] = listed(world, 'phone')
    assert [(one['person'], one['choice'], one['text']) for one in own['answers']] == \
        [('dana', 'No', 'Players like exact numbers.')]


def test_the_owner_decides_and_every_session_of_the_project_is_told(world: World) -> None:  # noqa: F811
    first = connect(world, 's1')['target']
    second = connect(world, 's2')['target']
    make_stakeholder(world)
    asked = propose(world, first).json()
    world.http.post(f"/v1/stakeholder-questions/{asked['id']}/send", headers=world.as_('phone'), json={})
    given = world.http.post(f"/v1/stakeholder-questions/{asked['id']}/answer", headers=world.as_('dana'),
                            json={'choice': 'No', 'text': 'Exact numbers.'}).json()['answers'][0]
    assert world.http.post(f"/v1/stakeholder-questions/{asked['id']}/decide", headers=world.as_('dana'),
                           json={'answer': given['id']}).status_code == 404, "only the owner decides"
    decided = world.http.post(f"/v1/stakeholder-questions/{asked['id']}/decide", headers=world.as_('phone'),
                              json={'answer': given['id']}).json()
    assert decided['state'] == 'decided' and decided['decision'] == 'No: Exact numbers.'

    for target in (first, second):
        [told] = world.http.get(f'/v1/targets/{target}/responses', params={'wait': 0},
                                headers=world.as_('session')).json()['decisions']
        assert told['title'] == 'Should prices round to 5?' and told['decision'] == 'No: Exact numbers.'
        assert told['answeredBy'] == 'dana'
        again = world.http.get(f'/v1/targets/{target}/responses', params={'wait': 0}, headers=world.as_('session'))
        assert again.json()['decisions'] == [], 'told once'
    # A session that starts later is told on connecting.
    later = connect(world, 's3')
    assert [one['decision'] for one in later['decisions']] == ['No: Exact numbers.']
    assert world.http.get(f"/v1/targets/{later['target']}/responses", params={'wait': 0},
                          headers=world.as_('session')).json()['decisions'] == []
    # Decided: no more answers, and the stakeholder sees the decision.
    assert world.http.post(f"/v1/stakeholder-questions/{asked['id']}/answer", headers=world.as_('dana'),
                           json={'choice': 'Yes'}).status_code == 409
    assert listed(world, 'dana')[0]['decision'] == 'No: Exact numbers.'


def test_the_owner_can_decide_in_their_own_words(world: World) -> None:  # noqa: F811
    target = connect(world)['target']
    make_stakeholder(world)
    asked = propose(world, target).json()
    world.http.post(f"/v1/stakeholder-questions/{asked['id']}/send", headers=world.as_('phone'), json={})
    decided = world.http.post(f"/v1/stakeholder-questions/{asked['id']}/decide", headers=world.as_('phone'),
                              json={'text': 'Round to 5 below 100, exact above.'}).json()
    [told] = world.http.get(f'/v1/targets/{target}/responses', params={'wait': 0},
                            headers=world.as_('session')).json()['decisions']
    assert decided['decision'] == told['decision'] == 'Round to 5 below 100, exact above.'
    assert told['answeredBy'] is None
    assert world.http.post(f"/v1/stakeholder-questions/{asked['id']}/decide", headers=world.as_('phone'),
                           json={'text': 'Again'}).status_code == 409


def test_standing_approval_sends_at_once_to_the_named_stakeholders(world: World) -> None:  # noqa: F811
    store = world.http.app.state.store  # type: ignore[attr-defined]
    target = connect(world)['target']
    erin = store.add_person('erin')
    world.keys['erin'] = __import__('test_server').make_key(store, erin, 'client', {'see', 'answer'}, "Erin's phone")
    make_stakeholder(world, 'dana')
    make_stakeholder(world, 'erin')
    settings = world.http.get(f'/v1/targets/{target}/stakeholder-settings', headers=world.as_('phone')).json()
    assert settings == {'approveEach': True, 'stakeholders': ['dana', 'erin'], 'discord': False,
                        'showNewPages': False, 'unmentioned': ['dana', 'erin']}
    assert world.http.put(f'/v1/targets/{target}/stakeholder-settings', headers=world.as_('phone'),
                          json={'approveEach': False}).json()['approveEach'] is False
    out = propose(world, target, to=['erin']).json()
    assert out['state'] == 'out'
    assert listed(world, 'dana') == [] and [one['id'] for one in listed(world, 'erin')] == [out['id']]
    assert world.http.post(f"/v1/stakeholder-questions/{out['id']}/answer", headers=world.as_('dana'),
                           json={'choice': 'Yes'}).status_code == 404, 'not for her'
    wrong = propose(world, target, to=['nobody'])
    assert wrong.status_code == 400 and 'dana, erin' in wrong.json()['detail']
    # Only the owner sets it.
    assert world.http.put(f'/v1/targets/{target}/stakeholder-settings', headers=world.as_('dana'),
                          json={'approveEach': True}).status_code == 404


def test_without_stakeholders_a_question_waits_as_a_draft(world: World) -> None:  # noqa: F811
    target = connect(world)['target']
    world.http.put(f'/v1/targets/{target}/stakeholder-settings', headers=world.as_('phone'), json={'approveEach': False})
    draft = propose(world, target).json()
    assert draft['state'] == 'draft'
    refused = world.http.post(f"/v1/stakeholder-questions/{draft['id']}/send", headers=world.as_('phone'), json={})
    assert refused.status_code == 409 and 'no stakeholders' in refused.json()['detail']
    withdrawn = world.http.post(f"/v1/stakeholder-questions/{draft['id']}/withdraw", headers=world.as_('phone'))
    assert withdrawn.json()['state'] == 'withdrawn'


def test_a_removed_stakeholder_no_longer_sees_or_answers(world: World) -> None:  # noqa: F811
    target = connect(world)['target']
    share = make_stakeholder(world).json()
    asked = propose(world, target).json()
    world.http.post(f"/v1/stakeholder-questions/{asked['id']}/send", headers=world.as_('phone'), json={})
    assert len(listed(world, 'dana')) == 1
    world.http.post(f"/v1/shares/{share['id']}/remove", headers=world.as_('phone'))
    assert listed(world, 'dana') == []
    assert world.http.post(f"/v1/stakeholder-questions/{asked['id']}/answer", headers=world.as_('dana'),
                           json={'choice': 'Yes'}).status_code == 404
