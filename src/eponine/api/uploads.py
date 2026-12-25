"""Files that stakeholders send in under a question that asks for some.

Its owner says who may, person by person and project by project. The file goes
from the sender's browser straight to Havresac, with a ticket for that one file.
Its sender and the owner see it; other stakeholders don't. A session gets it
only once the owner passed it on."""

# No `from __future__ import annotations` here: FastAPI reads these functions'
# parameter types at run time, and several name things local to `add`.
import secrets
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException

from ..models import PassedFileOpened, StakeholderQuestion, UploadIn, UploadStarted
from ..store import Key, project_of
from .files import Files, make_ticket
from .server import Server

#: The most files one person has under one question.
MOST = 20
#: Someone sending ten files is one piece of news, not ten.
QUIET_FOR = 600.0


def add(app: FastAPI, server: Server) -> None:
    store = server.store
    questions = server.questions
    as_target = server.as_target
    answering = server.answering

    def havresac() -> Files:
        if server.files is None:
            raise HTTPException(404, 'this server has no place for files')
        return server.files

    def open_to(question_id: int, key: Key) -> Any:
        """The question, if this person may add files to it now."""
        row = store.stakeholder_question(question_id)
        if row is None or not store.sent_to(row, key.person_id):
            raise HTTPException(404, 'no such stakeholder question for you')
        if row['state'] != 'out':
            raise HTTPException(409, f'this question is {row["state"]}: it takes no more files')
        if not row['wants_files']:
            raise HTTPException(400, 'this question asks for no files')
        if not store.may_upload(row, key.person_id):
            raise HTTPException(403, 'you can\'t send files for this project: ask whoever asked you')
        return row

    def own_upload(question_id: int, upload_id: int, key: Key) -> Any:
        upload = store.upload(upload_id)
        if (upload is None or upload['question_id'] != question_id or upload['person_id'] != key.person_id
                or upload['removed_at'] is not None):
            raise HTTPException(404, 'no such file of yours')
        return upload

    @app.post('/v1/stakeholder-questions/{question_id}/uploads', response_model=UploadStarted)
    def start_upload(question_id: int, body: UploadIn, key: Annotated[Key, Depends(answering)]) -> dict[str, Any]:
        """Lets one file in. Asked again for the same one, it goes on with it."""
        files = havresac()
        row = open_to(question_id, key)
        with server.deciding:
            mine = [one for one in store.uploads_of(question_id) if one['person_id'] == key.person_id]
            known = next((one for one in mine if one['digest'] == body.digest and one['type'] == body.type), None)
            if known is None and len(mine) >= MOST:
                raise HTTPException(409, f'at most {MOST} files under one question: remove one first')
            upload_id = known['id'] if known else store.add_upload(
                question_id, key, secrets.token_hex(16), body.name, body.type, body.size, body.digest)
        upload = store.upload(upload_id)
        assert upload is not None
        return {**make_ticket(store, 'add', row['owner_id'], key, upload['bundle'], question=question_id, upload=upload_id),
                'address': files.address, 'upload': questions.upload_view(upload, None)}

    @app.post('/v1/stakeholder-questions/{question_id}/uploads/{upload_id}/arrived', response_model=StakeholderQuestion)
    def upload_arrived(question_id: int, upload_id: int, key: Annotated[Key, Depends(answering)],
                       background: BackgroundTasks) -> dict[str, Any]:
        """The sender's browser says all of it is there; Havresac is asked."""
        files = havresac()
        row = open_to(question_id, key)
        upload = own_upload(question_id, upload_id, key)
        if upload['arrived_at'] is None:
            state = files.call(store, 'GET', f"/v1/state/uploads/{upload['bundle']}")['state']
            if state != 'ready':
                raise HTTPException(409, 'not all of this file has arrived')
            latest = max((one['arrived_at'] or 0.0 for one in store.uploads_of(question_id)
                          if one['person_id'] == key.person_id), default=0.0)
            if store.upload_arrived(upload_id):
                if store.now() - latest > QUIET_FOR:
                    person = store.person(key.person_id)
                    questions.tell(background, row['owner_id'], row,
                                   f"{person['name'] if person else 'A stakeholder'} sent files: {row['title']}",
                                   'stakeholder-answer')
                questions.changed(row)
        return questions.view(row, key.person_id)

    @app.post('/v1/stakeholder-questions/{question_id}/uploads/{upload_id}/remove', response_model=StakeholderQuestion)
    def remove_upload(question_id: int, upload_id: int, key: Annotated[Key, Depends(answering)]) -> dict[str, Any]:
        """Its sender takes a file back, until the question is closed. It is
        deleted now; what a session has already fetched is not reached."""
        files = havresac()
        row = store.stakeholder_question(question_id)
        upload = own_upload(question_id, upload_id, key)
        if row is None or row['state'] != 'out':
            raise HTTPException(409, 'this question is closed: its files go by themselves')
        try:
            files.call(store, 'DELETE', f"/v1/state/uploads/{upload['bundle']}")
        except HTTPException as error:
            if error.status_code != 404:  # Nothing of it had come yet.
                raise
        store.remove_upload(upload_id, key)
        questions.changed(row)
        return questions.view(row, key.person_id)

    @app.get('/v1/targets/{target_id}/passed-files/{upload_id}', response_model=PassedFileOpened)
    def open_passed_file(target_id: str, upload_id: int, key: Annotated[Key, Depends(as_target)]) -> dict[str, Any]:
        """Where a session fetches a file its owner passed on. 404 once it is
        no longer kept, or if it never was passed on: it isn't said which."""
        files = havresac()
        target = server.owned_target(target_id, key)
        upload = store.upload(upload_id)
        if upload is None or not store.is_passed_to(upload, key.person_id, target['machine'], project_of(target)):
            raise HTTPException(404, 'no such file')
        if files.call(store, 'GET', f"/v1/state/uploads/{upload['bundle']}")['state'] != 'ready':
            raise HTTPException(404, 'no such file')
        ticket = make_ticket(store, 'view', key.person_id, key, upload['bundle'], target_id, upload=upload_id)
        return {'address': f"{files.address}/f/{upload['bundle']}/0?t={quote(ticket['ticket'], safe='')}",
                'expiresAt': ticket['expiresAt']}
