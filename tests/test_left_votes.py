"""A vote on a question whose session has ended goes to the project's next
session on the same computer: offered to one at a time, and settled only when
that one says it has told Claude."""

from __future__ import annotations

import threading
import time
from typing import Any

import pytest
from test_havresac import World, world  # noqa: F401

from eponine.api.sessions import REDELIVER_AFTER
from eponine.store import RESUMES_WITHIN

FILES = {'bundle': 'b' * 32, 'digest': 'sha256-4mib', 'vote': 'one', 'comments': False,
         'items': [{'label': 'Teal', 'type': 'image/png', 'size': 1, 'digest': 'a' * 64}]}


class Left:
    def __init__(self, world: World) -> None:  # noqa: F811
        self.world, self.http = world, world.eponine
        self.session, self.owner = world.key('sam'), world.key('sam', 'client')
        self.first = self.connect('first')
        self.ask(self.first, FILES)

    def connect(self, session: str, **other: str) -> str:
        return self.http.post('/v1/targets', headers=other.pop('key', None) or self.session, json={
            'tool': 'cc-docket', 'session': session, 'name': session, 'cwd': 'c', 'root': 'r', 'machine': 'm', **other,
        }).json()['target']

    def ask(self, target: str, files: dict[str, Any] | None) -> None:
        content = {} if files is None else {'files': files}
        self.http.put(f'/v1/targets/{target}/items', headers=self.session, json={'items': [
            {'id': 'q1', 'kind': 'question', 'title': 'Which cover?', 'status': 'open', 'meta': {}, 'content': content},
        ]}).raise_for_status()

    def end(self) -> None:
        self.http.post(f'/v1/targets/{self.first}/end', headers=self.session).raise_for_status()

    def vote(self) -> dict[str, Any]:
        answer = self.http.post(f'/v1/targets/{self.first}/items/q1/responses', headers=self.owner, json={
            'action': 'answer', 'itemRevision': 1, 'client': 'page', 'choices': ['Teal']})
        assert answer.status_code == 200, answer.text
        return answer.json()

    def told(self, target: str) -> dict[str, Any]:
        return self.http.get(f'/v1/targets/{target}/responses', params={'wait': 0}, headers=self.session).json()

    def seen(self, target: str, *ids: str) -> int:
        return self.http.post(f'/v1/targets/{target}/left/seen', headers=self.session, json={'ids': list(ids)}).json()['seen']

    def outcome(self, vote: dict[str, Any], **said: Any) -> str:
        return self.http.post(f"/v1/targets/{self.first}/responses/{vote['id']}/outcome", headers=self.session,
                              json=said).json()['state']

    def pass_time(self, seconds: float) -> None:
        self.world.at[0] += seconds + 1


@pytest.fixture
def left(world: World) -> Left:  # noqa: F811
    return Left(world)


def test_a_vote_for_an_ended_session_goes_to_the_next_one(left: Left) -> None:
    left.end()
    vote = left.vote()
    assert vote['title'] == 'Which cover?'
    left.pass_time(RESUMES_WITHIN)
    second = left.connect('second')
    [given] = left.told(second)['left']
    assert given['session'] == 'first' and given['item']['title'] == 'Which cover?'
    assert given['response']['id'] == vote['id'] and given['response']['target'] == left.first
    assert left.told(second)['left'] == [], 'its word may be on the way'
    third = left.connect('third')
    assert left.told(third)['left'] == [], 'one session at a time'
    assert left.seen(third, vote['id']) == 0, 'only the one it was offered to settles it'
    assert left.seen(second, vote['id'], 'nothing') == 1 and left.seen(second, vote['id']) == 0

    # Settled: nobody is told again, not even the session it was for.
    left.pass_time(REDELIVER_AFTER)
    assert left.told(second)['left'] == left.told(third)['left'] == []
    left.connect('first')
    assert left.told(left.first)['responses'] == []
    shown = left.http.get('/v1/targets', headers=left.owner).json()['targets']
    assert next(one for one in shown if one['id'] == left.first)['items'] == []


def test_a_read_still_open_when_the_session_ends_takes_nothing(left: Left) -> None:
    got: list[dict[str, Any]] = []
    reading = threading.Thread(daemon=True, target=lambda: got.append(left.http.get(
        f'/v1/targets/{left.first}/responses', params={'wait': 20}, headers=left.session).json()))
    reading.start()
    time.sleep(0.3)
    assert reading.is_alive()
    left.end()
    reading.join(timeout=5)
    assert not reading.is_alive(), 'it ends with the session'
    assert (got[0]['responses'], got[0]['left']) == ([], [])

    # One that was late to hear of it takes nothing either.
    vote = left.vote()
    assert left.told(left.first)['responses'] == []
    left.pass_time(RESUMES_WITHIN)
    [given] = left.told(left.connect('second'))['left']
    assert given['response']['id'] == vote['id'], 'the next session gets it at once'


def test_the_session_it_was_for_comes_first_if_it_comes_back(left: Left) -> None:
    left.end()
    left.vote()
    second = left.connect('second')
    assert left.told(second)['left'] == [], 'it may only be restarting'
    left.connect('first')
    left.pass_time(RESUMES_WITHIN)
    assert left.told(second)['left'] == []
    assert len(left.told(left.first)['responses']) == 1


def test_a_session_that_never_says_it_has_it_loses_nothing(left: Left) -> None:
    left.end()
    vote = left.vote()
    left.pass_time(RESUMES_WITHIN)
    second = left.connect('second')
    assert len(left.told(second)['left']) == 1
    # Not to both at the same moment, but once the other has had its chance.
    left.connect('first')
    assert left.told(left.first)['responses'] == []
    left.pass_time(REDELIVER_AFTER)
    assert [one['id'] for one in left.told(left.first)['responses']] == [vote['id']]


def test_a_session_can_refuse_one(left: Left) -> None:
    left.end()
    vote = left.vote()
    left.pass_time(RESUMES_WITHIN)
    second = left.connect('second')
    assert len(left.told(second)['left']) == 1
    assert left.outcome(vote, accepted=False, reason='not signed') == 'review'
    [held] = left.http.get('/v1/review', headers=left.owner).json()['responses']
    assert held['id'] == vote['id'] and held['reason'] == 'not signed'
    left.pass_time(REDELIVER_AFTER)
    assert left.told(second)['left'] == [] and left.seen(second, vote['id']) == 0


def test_one_held_for_trust_stays_with_its_session_while_that_runs(left: Left) -> None:
    left.end()
    vote = left.vote()
    left.pass_time(RESUMES_WITHIN)
    second, third = left.connect('second'), left.connect('third')
    assert len(left.told(second)['left']) == 1
    left.outcome(vote, accepted=False, waiting='trust')
    left.pass_time(REDELIVER_AFTER)
    assert left.told(second)['left'] == left.told(third)['left'] == []
    # It started again, and may have lost it.
    left.connect('second')
    assert [one['response']['id'] for one in left.told(second)['left']] == [vote['id']]
    left.outcome(vote, accepted=False, waiting='trust')
    left.http.post(f'/v1/targets/{second}/end', headers=left.session).raise_for_status()
    left.pass_time(REDELIVER_AFTER)
    assert len(left.told(third)['left']) == 1
    assert left.seen(second, vote['id']) == 0 and left.seen(third, vote['id']) == 1


def test_one_held_for_trust_can_be_settled_once_trusted(left: Left) -> None:
    left.end()
    vote = left.vote()
    left.pass_time(RESUMES_WITHIN)
    second = left.connect('second')
    left.told(second)
    left.outcome(vote, accepted=False, waiting='trust')
    left.pass_time(10 * REDELIVER_AFTER)
    assert left.seen(second, vote['id']) == 1


@pytest.mark.parametrize('other', [{'machine': 'laptop'}, {'root': 'elsewhere'}, {'tool': 'another'}])
def test_not_to_another_project_computer_or_tool(left: Left, other: dict[str, str]) -> None:
    left.end()
    left.vote()
    left.pass_time(RESUMES_WITHIN)
    assert left.told(left.connect('second', **other))['left'] == []


def test_not_to_another_person(left: Left) -> None:
    left.end()
    left.vote()
    left.pass_time(RESUMES_WITHIN)
    robin = left.world.key('robin')
    theirs = left.connect('second', key=robin)  # type: ignore[arg-type]
    assert left.http.get(f'/v1/targets/{theirs}/responses', params={'wait': 0}, headers=robin).json()['left'] == []


def test_only_votes_and_not_an_answer_in_words(left: Left) -> None:
    left.ask(left.first, None)
    left.end()
    answer = left.http.post(f'/v1/targets/{left.first}/items/q1/responses', headers=left.owner, json={
        'action': 'answer', 'itemRevision': 2, 'client': 'page', 'text': 'Go on'})
    assert answer.json()['state'] == 'pending', answer.text
    left.pass_time(RESUMES_WITHIN)
    second = left.connect('second')
    assert left.told(second)['left'] == [], 'an answer in words still waits for its own session'
