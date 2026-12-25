"""Files that stakeholders send in: only by those let in, only what was
announced, seen by the sender and the owner alone, and given to a session only
once the owner passed it on."""

from __future__ import annotations

from typing import Any

import pytest
from test_demonstrations import Demo, demo  # noqa: F401
from test_havresac import PNG, world  # noqa: F401

from eponine.api.uploads import MOST
from eponine.havresac import digest
from eponine.havresac.types import looks_like

LOG = b'12:01 started\n<!doctype html><script>alert(1)</script>\n'


class Sending:
    def __init__(self, demo: Demo) -> None:  # noqa: F811
        self.demo, self.world, self.http, self.files = demo, demo.world, demo.http, demo.world.havresac
        self.dana, self.kim, self.owner, self.session = demo.dana, demo.kim, demo.owner, demo.session
        self.question = self.ask()
        self.let('dana')

    def ask(self, **body: Any) -> int:
        made = self.demo.propose(None, **{'wantsFiles': True, **body})
        assert made.status_code == 200, made.text
        assert self.demo.call(self.owner, made.json()['id'], 'send', {}).status_code == 200
        return made.json()['id']

    def let(self, person: str, may: bool = True) -> None:
        self.http.post('/v1/shares', headers=self.owner, json={
            'machine': 'm', 'root': 'r', 'person': person, 'stakeholder': True, 'canUpload': may}).raise_for_status()

    def start(self, who: dict[str, str], data: bytes = PNG, name: str = 'store.png', kind: str = 'image/png',
              question: int | None = None, **other: Any) -> Any:
        return self.http.post(f'/v1/stakeholder-questions/{question or self.question}/uploads', headers=who, json={
            'name': name, 'type': kind, 'size': len(data), 'digest': digest.of_bytes(data)[0], **other})

    def announce(self, started: dict[str, Any], data: bytes) -> Any:
        return self.files.put(f"/v1/uploads/{started['upload']['bundle']}", headers=bearer(started),
                              json={'pieces': digest.of_bytes(data)[1]})

    def piece(self, started: dict[str, Any], data: bytes, number: int = 0) -> Any:
        return self.files.put(f"/v1/uploads/{started['upload']['bundle']}/pieces/{number}", headers=bearer(started),
                              content=data[number * digest.PIECE:(number + 1) * digest.PIECE])

    def arrived(self, who: dict[str, str], started: dict[str, Any]) -> Any:
        return self.http.post(f"/v1/stakeholder-questions/{self.question}/uploads/{started['upload']['id']}/arrived", headers=who)

    def send(self, who: dict[str, str], data: bytes = PNG, **how: Any) -> dict[str, Any]:
        answer = self.start(who, data, **how)
        assert answer.status_code == 200, answer.text
        assert self.announce(answer.json(), data).status_code == 200
        assert self.piece(answer.json(), data).json()['state'] == 'ready'
        assert self.arrived(who, answer.json()).status_code == 200
        return answer.json()['upload']

    def open(self, who: dict[str, str], upload: dict[str, Any]) -> int:
        """What someone gets who opens a file on the page."""
        ticket = self.http.post('/v1/files/tickets', headers=who, json={'upload': upload['id']})
        if ticket.status_code != 200:
            return ticket.status_code
        return self.files.get(f"/f/{upload['bundle']}/0", params={'t': ticket.json()['ticket']}).status_code

    def is_kept(self, upload: dict[str, Any]) -> bool:
        return f"{upload['bundle']}/0" in self.world.on_disk()

    def pass_on(self, *uploads: dict[str, Any]) -> Any:
        return self.demo.call(self.owner, self.question, 'pass-on', {'files': [one['id'] for one in uploads], 'note': 'look'})

    def fetch(self, upload: dict[str, Any], target: str | None = None) -> Any:
        found = self.http.get(f"/v1/targets/{target or self.demo.target}/passed-files/{upload['id']}", headers=self.session)
        if found.status_code != 200:
            return found
        return self.files.get(found.json()['address'].removeprefix(self.world.files.address))


def bearer(started: dict[str, Any]) -> dict[str, str]:
    return {'Authorization': f"Bearer {started['ticket']}"}


@pytest.fixture
def sending(demo: Demo) -> Sending:  # noqa: F811
    return Sending(demo)


def test_a_file_reaches_the_owner_and_only_what_is_passed_on_reaches_a_session(sending: Sending) -> None:
    first, second = sending.send(sending.dana), sending.send(sending.dana, LOG, name='run.log', kind='text/plain')
    assert (sending.world.people['sam'], 'dana sent files: Which cover?') in sending.world.push.said
    assert len([one for one in sending.world.push.said if 'sent files' in one[1]]) == 1, 'one piece of news, not two'

    seen = sending.demo.seen_by(sending.owner, sending.question)
    assert seen and [one['name'] for one in seen['uploads']] == ['store.png', 'run.log']
    assert seen['senders'] == [{'person': 'dana', 'canUpload': True}, {'person': 'kim', 'canUpload': False}]
    assert sending.open(sending.owner, first) == sending.open(sending.dana, first) == 200

    # Nothing of it has reached the session, however it asks.
    assert sending.demo.told()['passedOn'] == [] and sending.fetch(first).status_code == 404
    assert sending.files.get(f"/v1/bundles/{first['bundle']}", headers=sending.session).status_code == 404
    assert sending.files.delete(f"/v1/bundles/{first['bundle']}", headers=sending.session).status_code == 404

    assert sending.pass_on(first).status_code == 200
    [passed] = sending.demo.told()['passedOn']
    assert passed['words'] == [] and passed['note'] == 'look'
    assert passed['files'] == [{'id': first['id'], 'person': 'dana', 'name': 'store.png', 'type': 'image/png',
                                'size': len(PNG), 'digest': digest.of_bytes(PNG)[0]}]
    assert sending.fetch(first).content == PNG
    assert sending.fetch(second).status_code == 404, 'that one was not passed on'
    seen = sending.demo.seen_by(sending.owner, sending.question)
    assert seen and [one['passedOnAt'] is not None for one in seen['uploads']] == [True, False]


def test_a_stakeholder_sees_only_their_own(sending: Sending) -> None:
    upload = sending.send(sending.dana)
    sending.pass_on(upload)
    theirs, own = (sending.demo.seen_by(who, sending.question) for who in (sending.kim, sending.dana))
    assert theirs and own
    assert theirs['uploads'] == [] and theirs['senders'] == [] and theirs['canUpload'] is False
    assert [one['id'] for one in own['uploads']] == [upload['id']] and own['canUpload'] is True
    assert own['uploads'][0]['passedOnAt'] is None, 'what becomes of it is not theirs to see'
    assert sending.open(sending.kim, upload) == sending.open(sending.demo.other, upload) == 404


def test_only_someone_switched_on_and_only_while_it_is_open(sending: Sending) -> None:
    assert sending.start(sending.kim).status_code == 403
    assert sending.start(sending.demo.other).status_code == 404
    assert sending.start(sending.dana, question=sending.ask(wantsFiles=False)).status_code == 400
    started = sending.start(sending.dana).json()
    sending.let('dana', False)
    assert sending.start(sending.dana).status_code == 403
    assert sending.announce(started, PNG).status_code == 401, 'the permission it had is gone too'
    sending.let('dana')
    sending.demo.call(sending.owner, sending.question, 'decide', {'text': 'Done'}).raise_for_status()
    assert sending.start(sending.dana).status_code == 409 and sending.announce(started, PNG).status_code == 401
    team = {'machine': 'm', 'root': 'r', 'person': 'kim', 'canUpload': True}
    assert sending.http.post('/v1/shares', headers=sending.owner, json=team).status_code == 400, 'for stakeholders only'


def test_a_permission_is_for_that_one_file(sending: Sending) -> None:
    started = sending.start(sending.dana).json()
    other = PNG + b'more'
    assert sending.announce(started, other).status_code == 422
    assert sending.files.put('/v1/uploads/' + 'z' * 32, headers=bearer(started), json={'pieces': ['a' * 64]}).status_code == 404
    assert sending.files.get('/v1/view', headers=bearer(started)).status_code == 403, 'it opens nothing'
    told = sending.http.post('/v1/files/tickets/check', json={'ticket': started['ticket']}).json()
    assert told['file']['project'] == 'r' and set(told) == {'kind', 'owner', 'bundle', 'expiresAt', 'file'}
    # Kim, with dana's file number, can neither finish nor remove it.
    sending.let('kim')
    path = f"/v1/stakeholder-questions/{sending.question}/uploads/{started['upload']['id']}"
    assert {sending.http.post(f'{path}/{what}', headers=sending.kim).status_code for what in ('arrived', 'remove')} == {404}


def test_an_upload_goes_on_where_it_stopped(sending: Sending) -> None:
    data = PNG + b'\0' * digest.PIECE
    started = sending.start(sending.dana, data).json()
    assert sending.announce(started, data).json()['missing'] == [0, 1]
    assert sending.piece(started, data, 0).json() == {'state': 'waiting', 'missing': [1]}
    assert sending.arrived(sending.dana, started).status_code == 409
    seen = sending.demo.seen_by(sending.owner, sending.question)
    assert seen and seen['uploads'] == [], 'the owner hears of it once it is all there'
    again = sending.start(sending.dana, data).json()
    assert again['upload'] == started['upload']
    assert sending.announce(again, data).json()['missing'] == [1]
    assert sending.piece(again, data, 1).json()['state'] == 'ready'
    assert sending.arrived(sending.dana, again).status_code == 200


def test_what_is_taken_and_what_is_not(sending: Sending) -> None:
    def refused(data: bytes, kind: str) -> int:
        started = sending.start(sending.dana, data, kind=kind).json()
        announced = sending.announce(started, data)
        return announced.status_code if announced.status_code != 200 else sending.piece(started, data).status_code

    assert refused(LOG, 'text/html') == refused(b'PK\x03\x04zip', 'application/zip') == 415
    assert refused(b'<svg/>', 'image/svg+xml') == 415
    assert refused(b'MZ\x90\0program', 'text/plain') == 415, 'a program called .txt'
    assert refused(LOG, 'image/png') == 415
    big = sending.start(sending.dana, size=50 * 2 ** 20 + 1).json()
    assert sending.announce(big, PNG).status_code in (413, 422)
    limits = sending.files.get('/v1/limits').json()['uploads']
    assert limits['fileBytes'] == 50 * 2 ** 20 and limits['types']['log'] == 'text/plain' and 'zip' not in limits['types']


def test_a_web_page_called_a_log_is_shown_as_text(sending: Sending) -> None:
    upload = sending.send(sending.dana, LOG, name='page.log', kind='text/plain')
    ticket = sending.http.post('/v1/files/tickets', headers=sending.owner, json={'upload': upload['id']}).json()['ticket']
    shown = sending.files.get(f"/f/{upload['bundle']}/0", params={'t': ticket})
    assert shown.headers['content-type'] == 'text/plain; charset=utf-8' and shown.headers['x-content-type-options'] == 'nosniff'
    assert 'sandbox' in shown.headers['content-security-policy']


def test_text_in_the_encodings_logs_come_in() -> None:
    assert all(looks_like('text/plain', text) for text in (
        'größe\r\n'.encode(), 'größe\r\n'.encode('cp1252'), 'größe'.encode('utf-16'), b'\x1b[31mred\x1b[0m', b'\xef\xbb\xbfhi'))


def test_taking_a_file_back(sending: Sending) -> None:
    upload = sending.send(sending.dana)
    sending.pass_on(upload)
    path = f'/v1/stakeholder-questions/{sending.question}/uploads'
    after = sending.http.post(f"{path}/{upload['id']}/remove", headers=sending.dana)
    assert after.status_code == 200 and after.json()['uploads'] == []
    assert not sending.is_kept(upload) and sending.fetch(upload).status_code == 404
    assert sending.pass_on(upload).status_code == 409
    # One that never began to arrive can be taken back too.
    started = sending.start(sending.dana, LOG, kind='text/plain').json()
    assert sending.http.post(f"{path}/{started['upload']['id']}/remove", headers=sending.dana).status_code == 200


def test_files_go_a_week_after_the_question_is_closed_or_after_ninety_days(sending: Sending) -> None:
    upload = sending.send(sending.dana)
    sending.pass_on(upload)
    sending.world.tend()
    sending.world.later(60)
    sending.world.tend()
    assert sending.is_kept(upload), 'kept while the question is open, longer than what is shared'
    sending.demo.call(sending.owner, sending.question, 'decide', {'text': 'Thanks'}).raise_for_status()
    sending.world.tend()
    sending.world.later(6)
    sending.world.tend()
    assert sending.fetch(upload).content == PNG
    sending.world.later(1.1)
    sending.world.tend()
    assert not sending.is_kept(upload) and sending.fetch(upload).status_code == 404

    sending.question = sending.ask()
    upload = sending.send(sending.dana)
    for days, is_kept in ((60, True), (29, True), (1.1, False)):
        sending.world.later(days)
        sending.world.tend()
        assert sending.is_kept(upload) is is_kept


def test_nobody_can_fill_it_alone(sending: Sending, monkeypatch: pytest.MonkeyPatch) -> None:
    for number in range(MOST):
        assert sending.start(sending.dana, LOG + bytes(str(number), 'ascii'), kind='text/plain').status_code == 200
    assert sending.start(sending.dana).status_code == 409
    sending.question = sending.ask()
    monkeypatch.setattr('eponine.havresac.config.Settings.sender_bytes', property(lambda _: len(PNG) + 10))
    sending.send(sending.dana)
    second = sending.start(sending.dana, LOG, kind='text/plain').json()
    assert sending.announce(second, LOG).status_code == 507
    sending.let('kim')
    assert sending.announce(sending.start(sending.kim, LOG, kind='text/plain').json(), LOG).status_code == 200, 'each their own'


def test_a_browser_on_the_page_may_send_there(sending: Sending) -> None:
    started = sending.start(sending.dana).json()
    asked = sending.files.options(f"/v1/uploads/{started['upload']['bundle']}/pieces/0")
    assert asked.headers['access-control-allow-origin'] == '*' and asked.headers['access-control-allow-methods'] == 'PUT'
    assert sending.announce(started, PNG).headers['access-control-allow-origin'] == '*'


def test_another_project_cannot_have_what_was_passed_on(sending: Sending) -> None:
    upload = sending.send(sending.dana)
    sending.pass_on(upload)
    elsewhere = sending.http.post('/v1/targets', headers=sending.session, json={
        'tool': 'cc-docket', 'session': 'x', 'name': 'n', 'cwd': 'c', 'root': 'other', 'machine': 'm'}).json()['target']
    assert sending.fetch(upload, elsewhere).status_code == 404
    assert sending.fetch(upload, sending.demo.connect('another')).content == PNG
