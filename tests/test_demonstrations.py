"""Demonstrations: files shown to a project's stakeholders, to look at, vote on
and comment on. A vote stays open, and can be changed, until its owner closes
it; what stakeholders say reaches a session only when the owner passes it on."""

from __future__ import annotations

from typing import Any

import pytest
from test_havresac import PNG, World, put, world  # noqa: F401

from eponine.api.stakeholders import LONGEST
from eponine.havresac import digest


class Demo:
    """A project with two stakeholders and pictures to show them."""

    def __init__(self, world: World) -> None:
        self.world, self.http = world, world.eponine
        self.session, self.owner = world.key('sam'), world.key('sam', 'client')
        self.dana, self.kim = world.key('dana', 'client'), world.key('kim', 'client')
        self.other = world.key('robin', 'client')
        self.target = self.connect('s')
        for person in ('dana', 'kim'):
            self.share(person)
        self.bundle = put(world, self.session, attached=False)

    def connect(self, session: str) -> str:
        return self.http.post('/v1/targets', headers=self.session, json={
            'tool': 'cc-docket', 'session': session, 'name': 'n', 'cwd': 'c', 'root': 'r', 'machine': 'm'}).json()['target']

    def share(self, person: str) -> Any:
        answer = self.http.post('/v1/shares', headers=self.owner,
                                json={'machine': 'm', 'root': 'r', 'person': person, 'stakeholder': True})
        assert answer.status_code == 200, answer.text
        return answer.json()

    def files(self, *labels: str, **asks: Any) -> dict[str, Any]:
        return {'bundle': self.bundle, 'digest': digest.METHOD, **asks, 'items': [
            {'label': label, 'type': 'image/png', 'size': len(PNG), 'digest': 'a' * 64} for label in labels]}

    def propose(self, files: dict[str, Any] | None, **body: Any) -> Any:
        return self.http.post(f'/v1/targets/{self.target}/stakeholder-questions', headers=self.session,
                              json={'title': 'Which cover?', 'files': files, **body})

    def out(self, *labels: str, options: tuple[str, ...] = (), **asks: Any) -> int:
        made = self.propose(self.files(*labels, **asks), options=list(options))
        assert made.status_code == 200, made.text
        sent = self.call(self.owner, made.json()['id'], 'send', {})
        assert sent.status_code == 200, sent.text
        return made.json()['id']

    def call(self, who: dict[str, str], question: int, what: str, body: dict[str, Any] | None = None) -> Any:
        return self.http.post(f'/v1/stakeholder-questions/{question}/{what}', headers=who, json=body)

    def vote(self, who: dict[str, str], question: int, *votes: tuple[int, str | None, str], **more: Any) -> Any:
        return self.call(who, question, 'answer', {
            'votes': [{'file': file, 'vote': vote, 'comment': comment} for file, vote, comment in votes], **more})

    def seen_by(self, who: dict[str, str], question: int) -> dict[str, Any] | None:
        listed = self.http.get('/v1/stakeholder-questions', headers=who).json()['questions']
        return next((one for one in listed if one['id'] == question), None)

    def told(self, target: str | None = None) -> dict[str, Any]:
        return self.http.get(f'/v1/targets/{target or self.target}/responses', params={'wait': 0}, headers=self.session).json()

    def ticket(self, who: dict[str, str], question: int) -> Any:
        return self.http.post('/v1/files/tickets', headers=who, json={'question': question})

    def opens(self, ticket: str) -> int:
        return self.http.post('/v1/files/tickets/check', json={'ticket': ticket}).status_code


@pytest.fixture
def demo(world: World) -> Demo:  # noqa: F811
    return Demo(world)


def test_a_vote_can_be_changed_until_it_is_closed_and_each_sees_only_their_own(demo: Demo) -> None:
    question = demo.out('Red', 'Blue', vote='one', comments=True)
    assert demo.vote(demo.dana, question, (0, 'yes', ''), (1, None, 'Too dark')).status_code == 200
    assert demo.vote(demo.kim, question, (1, 'yes', '')).status_code == 200
    # They come back, find what they said, and change it.
    theirs = demo.seen_by(demo.dana, question)
    assert theirs['state'] == 'out' and [one['person'] for one in theirs['answers']] == ['dana']
    assert theirs['answers'][0]['votes'] == [{'file': 0, 'vote': 'yes', 'comment': ''},
                                             {'file': 1, 'vote': None, 'comment': 'Too dark'}]
    assert demo.vote(demo.dana, question, (1, 'yes', 'Better')).status_code == 200
    # The owner sees everyone's, by name, each once.
    assert {one['person']: [vote['file'] for vote in one['votes']] for one in demo.seen_by(demo.owner, question)['answers']} \
        == {'dana': [1], 'kim': [1]}
    # Closed: seen still, changed no more.
    assert demo.call(demo.owner, question, 'decide', {'text': 'Blue it is'}).status_code == 200
    assert demo.vote(demo.dana, question, (0, 'yes', '')).status_code == 409
    closed = demo.seen_by(demo.dana, question)
    assert closed['state'] == 'decided' and closed['answers'][0]['votes'][0]['file'] == 1 and closed['files']['bundle'] == demo.bundle


def test_the_files_open_for_those_it_was_sent_to_and_the_owner_also_once_closed(demo: Demo) -> None:
    draft = demo.propose(demo.files('Red')).json()['id']
    assert demo.ticket(demo.owner, draft).status_code == 200
    assert demo.ticket(demo.dana, draft).status_code == 404, 'not sent yet'
    assert demo.call(demo.owner, draft, 'send', {'to': ['dana']}).status_code == 200
    assert demo.ticket(demo.kim, draft).status_code == 404, 'a stakeholder, but it was not sent to them'
    assert demo.ticket(demo.other, draft).status_code == 404
    given = demo.ticket(demo.dana, draft).json()['ticket']
    assert demo.world.havresac.get(f'/f/{demo.bundle}/0', params={'t': given}).content == PNG
    assert demo.opens(given) == 200
    demo.call(demo.owner, draft, 'decide', {'text': 'Red'})
    assert demo.opens(given) == 200 and demo.ticket(demo.dana, draft).status_code == 200
    # Someone who is no longer a stakeholder has neither.
    share = next(one for one in demo.http.get('/v1/shares', headers=demo.owner).json()['given'] if one['person'] == 'dana')
    assert demo.http.post(f"/v1/shares/{share['id']}/remove", headers=demo.owner).status_code == 200
    assert demo.opens(given) == 401 and demo.ticket(demo.dana, draft).status_code == 404


def test_a_withdrawn_demonstration_opens_for_nobody_but_its_owner(demo: Demo) -> None:
    question = demo.out('Red')
    given = demo.ticket(demo.dana, question).json()['ticket']
    demo.call(demo.owner, question, 'withdraw')
    assert demo.opens(given) == 401 and demo.seen_by(demo.dana, question) is None
    assert demo.ticket(demo.owner, question).status_code == 200


def test_a_question_without_files_gives_no_ticket(demo: Demo) -> None:
    plain = demo.propose(None).json()
    assert plain['files'] is None and demo.ticket(demo.owner, plain['id']).status_code == 404


def test_the_owner_sees_who_has_opened_it_and_nobody_else_does(demo: Demo) -> None:
    question = demo.out('Red')
    assert demo.seen_by(demo.owner, question)['opened'] == []
    first = demo.call(demo.dana, question, 'opened')
    assert first.status_code == 200 and first.json()['opened'] == []
    demo.world.later(1)
    demo.call(demo.dana, question, 'opened')
    [one] = demo.seen_by(demo.owner, question)['opened']
    assert one['person'] == 'dana' and one['openedAt'] < demo.world.store.now() - 80000, 'when they first did'
    assert demo.call(demo.other, question, 'opened').status_code == 404
    assert demo.call(demo.owner, question, 'opened').status_code == 404, 'the owner is not one of them'


def test_words_passed_on_reach_every_session_and_the_vote_stays_open(demo: Demo) -> None:
    question = demo.out('Red', 'Blue', vote='each', comments=True)
    demo.vote(demo.dana, question, (0, 'no', 'Labels too small'), text='Close')
    demo.vote(demo.kim, question, (1, 'yes', ''))
    second = demo.connect('s2')
    assert demo.told()['passedOn'] == [], 'nothing reaches a session by itself'
    dana = next(one['id'] for one in demo.seen_by(demo.owner, question)['answers'] if one['person'] == 'dana')
    assert demo.call(demo.dana, question, 'pass-on', {'answers': [dana]}).status_code == 404, "only the owner's to do"
    assert demo.call(demo.owner, question, 'pass-on', {'answers': [dana], 'note': 'Fix the labels'}).json()['state'] == 'out'
    # Changed afterwards: what was passed on stays as it was.
    demo.vote(demo.dana, question, (0, 'yes', ''))
    for target in (demo.target, second):
        [passed] = demo.told(target)['passedOn']
        assert passed['question'] == question and passed['note'] == 'Fix the labels' and passed['words'] == [
            {'person': 'dana', 'text': 'Red: no. Labels too small\nBlue: no vote\nAbout all of them: Close'}]
    # Offered again until a session says it has it.
    assert demo.told()['passedOn'] == []
    demo.world.at[0] += 200
    assert [one['id'] for one in demo.told()['passedOn']] == [passed['id']]
    seen = demo.http.post(f'/v1/targets/{demo.target}/passed-on/seen', headers=demo.session, json={'ids': [passed['id'], 99]})
    assert seen.json() == {'seen': 1}
    demo.world.at[0] += 200
    assert demo.told()['passedOn'] == [] and demo.told()['decisions'] == []


def test_what_was_passed_on_before_a_decision_is_not_offered_to_sessions_that_begin_later(demo: Demo) -> None:
    closed, still_out = demo.out('Red', vote='each'), demo.out('Blue', vote='each')
    for question in (closed, still_out):
        demo.vote(demo.dana, question, (0, 'yes', ''))
        [answer] = demo.seen_by(demo.owner, question)['answers']
        demo.call(demo.owner, question, 'pass-on', {'answers': [answer['id']], 'note': 'Go on'}).raise_for_status()
    [answer] = demo.seen_by(demo.owner, closed)['answers']
    demo.call(demo.owner, closed, 'decide', {'answer': answer['id']}).raise_for_status()
    later = demo.connect('later')
    assert [one['question'] for one in demo.told(later)['passedOn']] == [still_out]
    # One that was there, and away all the while, gets the owner's words all the same.
    demo.connect('s')
    assert [one['question'] for one in demo.told()['passedOn']] == [closed, still_out]


def test_an_answer_changed_since_the_owner_read_it_is_not_passed_on(demo: Demo) -> None:
    question = demo.out('Red', vote='each')
    demo.vote(demo.dana, question, (0, 'yes', ''))
    [old] = demo.seen_by(demo.owner, question)['answers']
    demo.vote(demo.dana, question, (0, 'no', ''))
    assert demo.call(demo.owner, question, 'pass-on', {'answers': [old['id']]}).status_code == 409
    [new] = demo.seen_by(demo.owner, question)['answers']
    demo.call(demo.owner, question, 'decide', {'answer': new['id']})
    assert demo.call(demo.owner, question, 'pass-on', {'answers': [new['id']]}).status_code == 409, 'closed'
    [decision] = demo.told()['decisions']
    assert decision['decision'] == 'Red: no' and decision['answeredBy'] == 'dana'


def test_what_was_chosen_is_told_in_words(demo: Demo) -> None:
    question = demo.out('Same', 'Same', vote='one', comments=True, options=('Neither',))
    demo.vote(demo.dana, question, (1, 'yes', 'Warm'))
    demo.vote(demo.kim, question, (0, None, 'Cold'), choice='Neither')
    answers = {one['person']: one['id'] for one in demo.seen_by(demo.owner, question)['answers']}
    demo.call(demo.owner, question, 'pass-on', {'answers': list(answers.values())})
    [passed] = demo.told()['passedOn']
    assert {one['person']: one['text'] for one in passed['words']} == {
        'dana': 'Chose: Same (file 2)\nAbout Same (file 2): Warm', 'kim': 'Chose: Neither\nAbout Same (file 1): Cold'}


@pytest.mark.parametrize(('asks', 'votes', 'more'), [
    ({'vote': 'one'}, [(0, 'yes', ''), (1, 'yes', '')], {}),
    ({'vote': 'one'}, [(0, 'no', '')], {}),
    ({'vote': 'one'}, [(0, 'yes', '')], {'choice': 'Neither'}),
    ({'vote': 'each'}, [(0, 'yes', ''), (0, 'no', '')], {}),
    ({'vote': 'each'}, [(2, 'yes', '')], {}),
    ({'vote': 'each'}, [(0, 'yes', 'Nice')], {}),
    ({'comments': True}, [(0, 'yes', '')], {}),
    ({'vote': 'each'}, [(0, None, '')], {}),
    ({'comments': True}, [(0, None, 'x' * 2000), (1, None, 'x' * 2000)], {'text': 'x' * (LONGEST - 3999)}),
])
def test_an_answer_that_is_not_what_was_asked_for_is_refused(demo: Demo, asks: Any, votes: Any, more: Any) -> None:
    question = demo.out('Red', 'Blue', options=('Neither',), **asks)
    assert demo.vote(demo.dana, question, *votes, **more).status_code == 400
    assert demo.seen_by(demo.owner, question)['answers'] == []


def test_votes_on_a_question_without_files_are_refused(demo: Demo) -> None:
    question = demo.propose(None).json()['id']
    demo.call(demo.owner, question, 'send', {})
    assert demo.vote(demo.dana, question, (0, 'yes', '')).status_code == 400


def test_one_switch_lets_a_demonstration_go_out_too(demo: Demo) -> None:
    assert demo.propose(demo.files('Red')).json()['state'] == 'draft'
    demo.http.put(f'/v1/targets/{demo.target}/stakeholder-settings', headers=demo.owner, json={'approveEach': False})
    assert demo.propose(demo.files('Red')).json()['state'] == 'out'


def test_files_go_a_week_after_the_vote_is_closed_not_after_the_first_vote(demo: Demo) -> None:
    question = demo.out('Red', vote='each')
    demo.world.tend()
    demo.vote(demo.dana, question, (0, 'yes', ''))
    demo.world.later(10)
    demo.world.tend()
    assert demo.world.on_disk(), 'voted on ten days ago, and still open'
    demo.call(demo.owner, question, 'decide', {'text': 'Yes'})
    demo.world.tend()
    demo.world.later(6)
    demo.world.tend()
    assert demo.world.on_disk()
    demo.world.later(1.1)
    demo.world.tend()
    assert demo.world.on_disk() == []


def test_files_shown_to_others_go_after_a_month_though_the_vote_is_open(demo: Demo) -> None:
    # Also when the tool said a question would point to them, which is 90 days otherwise.
    demo.bundle = put(demo.world, demo.session, attached=True)
    demo.out('Red', vote='each')
    demo.world.tend()
    demo.world.later(29)
    demo.world.tend()
    assert demo.world.on_disk()
    demo.world.later(1.1)
    demo.world.tend()
    assert demo.world.on_disk() == []


def test_naming_someone_elses_files_shows_nothing_of_them(demo: Demo) -> None:
    theirs = put(demo.world, demo.world.key('robin'))
    demo.bundle = theirs
    question = demo.out('Red')
    given = demo.ticket(demo.dana, question).json()['ticket']
    said = demo.http.post('/v1/files/tickets/check', json={'ticket': given}).json()
    assert said['owner'] == demo.world.people['sam'], 'the one who asks, never the one who has them'
    held = demo.http.post('/v1/files/in-use', json={'bundles': [{'bundle': theirs, 'owner': demo.world.people['robin']}]})
    assert held.json() == {'inUse': [], 'shown': []}


def test_a_new_custom_page_waits_for_the_owner_only_if_they_said_so(demo: Demo) -> None:
    settings = f'/v1/targets/{demo.target}/stakeholder-settings'
    custom = {**demo.files('Red'), 'page': {'size': 10, 'digest': 'b' * 64}}
    demo.http.put(settings, headers=demo.owner, json={'approveEach': False})
    assert demo.propose(custom).json()['state'] == 'out', "the project's switch covers these too"
    assert demo.http.put(settings, headers=demo.owner, json={'showNewPages': True}).json()['showNewPages'] is True
    assert demo.propose(custom).json()['state'] == 'draft'
    assert demo.propose(demo.files('Red')).json()['state'] == 'out', 'nothing but a new page waits'


def test_what_has_no_file_needs_a_page_to_be_in(demo: Demo) -> None:
    loose = {**demo.files('Red'), 'items': [{'label': 'Rust'}]}
    assert demo.propose(loose).status_code == 422
    assert demo.propose({**loose, 'page': {'size': 10, 'digest': 'b' * 64}}).status_code == 200
    assert demo.propose({**demo.files('Red'), 'items': [{'label': 'Rust', 'size': 3}]}).status_code == 422
