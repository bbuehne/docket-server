"""Stakeholder questions: what to build, for the people who decide it.

A session proposes; its owner sends (or the project's standing approval does);
stakeholders answer on the page; every answer comes back to the owner, who
decides; the decision goes to the project's sessions. A question may have files
to look at and vote on. It stays open, and each answer can be changed, until the
owner decides it. Nothing a stakeholder writes reaches a session unless the
owner decides on it or passes it on."""

# No `from __future__ import annotations` here: FastAPI reads these functions'
# parameter types at run time, and several name things local to `add`.
import json
from typing import Annotated, Any

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request

from ..callers import is_local, public_base
from ..discord import is_webhook
from ..models import (
    StakeholderAnswerIn, StakeholderDecideIn, StakeholderEditIn, StakeholderQuestion, StakeholderQuestionIn,
    StakeholderPassOnIn, StakeholderQuestions, StakeholderSettings, StakeholderSettingsIn,
)
from ..store import Key, project_of, Store
from .server import Questions, Server


#: An answer's words, comments on its files included.
LONGEST = 4000


def add(app: FastAPI, server: Server) -> None:
    store = server.store
    hub = server.hub
    push = server.push
    notices = server.notices
    as_target = server.as_target
    seeing = server.seeing
    answering = server.answering
    managing = server.managing

    def names_of(ids: list[int]) -> list[str]:
        people = [store.person(one) for one in ids]
        return [person['name'] for person in people if person]

    def upload_view(row: Any, passed_at: float | None) -> dict[str, Any]:
        return {'id': row['id'], 'person': row['person_name'], 'name': row['name'], 'type': row['type'],
                'size': row['size'], 'digest': row['digest'], 'bundle': row['bundle'], 'addedAt': row['added_at'],
                'arrivedAt': row['arrived_at'], 'passedOnAt': passed_at}

    def senders_of(row: Any) -> list[dict[str, Any]]:
        """Whom a question that asks for files is for (a draft for nobody in
        particular: all the project's), and who of them may send any."""
        whom = json.loads(row['addressees']) or store.stakeholders_of(row['owner_id'], row['machine'], row['root'])
        may = store.uploaders_of(row['owner_id'], row['machine'], row['root'])
        people = [store.person(one) for one in whom]
        return [{'person': one['name'], 'canUpload': one['id'] in may} for one in people if one]

    def question_view(row: Any, person_id: int) -> dict[str, Any]:
        mine = row['owner_id'] == person_id
        owner = store.person(row['owner_id'])
        passed = store.passed_at(row['id']) if mine else {}
        answers = [{'id': one['id'], 'person': one['person_name'], 'choice': one['choice'], 'text': one['text'],
                    'votes': json.loads(one['votes']), 'words': words_of(row, one), 'answeredAt': one['answered_at'],
                    'passedOnAt': passed.get(one['id'])}
                   for one in store.stakeholder_answers(row['id']) if mine or one['person_id'] == person_id]
        handed = store.files_passed_at(row['id']) if mine else {}
        uploads = [upload_view(one, handed.get(one['id'])) for one in store.uploads_of(row['id'])
                   if (mine and one['arrived_at'] is not None) or one['person_id'] == person_id]
        addressees = json.loads(row['addressees'])
        return {'id': row['id'], 'project': server.project_name_of(row['root']), 'owner': owner['name'] if owner else '',
                'machine': row['machine'] if mine else None, 'root': row['root'] if mine else None,
                'title': row['title'], 'context': row['context'], 'options': json.loads(row['options']),
                'recommend': row['recommend'], 'to': names_of(addressees) if mine else [],
                'state': row['state'], 'createdAt': row['created_at'], 'sentAt': row['sent_at'],
                'decidedAt': row['decided_at'], 'decision': row['decision'], 'answers': answers, 'mine': mine,
                'files': None if row['files'] is None else json.loads(row['files']),
                'wantsFiles': bool(row['wants_files']), 'canUpload': not mine and store.may_upload(row, person_id),
                'uploads': uploads, 'senders': senders_of(row) if mine and row['wants_files'] else [],
                'opened': [{'person': one['person_name'], 'openedAt': one['opened_at']}
                           for one in store.opened(row['id'])] if mine else []}

    def stakeholder_changed(row: Any) -> None:
        """Tells the owner's and the addressees' open clients to read it again."""
        for person_id in {row['owner_id'], *json.loads(row['addressees'])}:
            hub.publish(person_id, 'stakeholder', {'id': row['id']})

    def resolve_addressees(owner_id: int, machine: str, root: str, names: list[str]) -> list[int]:
        """The stakeholders a question is for, by name; none named means all."""
        stakeholders = store.stakeholders_of(owner_id, machine, root)
        if not names:
            return stakeholders
        chosen = []
        for name in names:
            person = store.person_by_name(name)
            if person is None or person['id'] not in stakeholders:
                known = ', '.join(names_of(stakeholders)) or 'none yet'
                raise HTTPException(400, f'{name} is not a stakeholder of this project (its stakeholders: {known})')
            chosen.append(person['id'])
        return sorted(set(chosen))

    def tell(background: BackgroundTasks, person_id: int, row: Any, title: str, purpose: str) -> None:
        """A notification to a person's devices about a stakeholder question,
        titled by what it is about (push.PURPOSES)."""
        item = {'id': f's{row["id"]}', 'title': title, 'meta': {}}

        def still() -> bool:
            # Asked before a notification that failed is tried again.
            now = store.stakeholder_question(row['id'])
            if now is None:
                return False
            if purpose == 'stakeholder-draft':
                return now['state'] == 'draft'
            if purpose == 'stakeholder-question':
                return (now['state'] == 'out' and is_for(now, person_id)
                        and all(one['person_id'] != person_id for one in store.stakeholder_answers(row['id'])))
            return now['state'] == 'out'

        background.add_task(push.notify, person_id, [item], server.project_name_of(row['root']), None, purpose, still=still)

    def is_for(row: Any, person_id: int) -> bool:
        """Whether a question was sent to someone who still is a stakeholder."""
        return (person_id in json.loads(row['addressees'])
                and person_id in store.stakeholders_of(row['owner_id'], row['machine'], row['root']))

    def wake_sessions(row: Any) -> None:
        """The project's sessions: for a decision, words passed on, or another number of drafts."""
        server.wake_project(row['owner_id'], row['machine'], row['root'])

    def address_for(owner_id: int, request: Request) -> str:
        """This server's address as people reach it, for a link sent elsewhere.
        A session may call from this machine or its own network, by a name
        that means nothing to anyone else: so it is the one its owner's own
        page last used, where that is known."""
        return store.noted(f'address:{owner_id}') or public_base(request)

    def note_address(owner_id: int, request: Request) -> None:
        name, address = f'address:{owner_id}', public_base(request)
        known = store.noted(name)
        if address != known and (known is None or not is_local(request)):
            store.note(name, address)

    def owned_question(question_id: int, key: Key) -> Any:
        row = store.stakeholder_question(question_id)
        if row is None or row['owner_id'] != key.person_id:
            raise HTTPException(404, 'no such stakeholder question of yours')
        return row

    def send_out(row: Any, background: BackgroundTasks, request: Request) -> None:
        """A question goes out: its stakeholders' devices are notified, and the
        project's Discord channel, if it has one, is told: link only."""
        addressees = json.loads(row['addressees'])
        for person_id in addressees:
            tell(background, person_id, row, row['title'], 'stakeholder-question')
        webhook = store.discord_webhook(row['owner_id'], row['machine'], row['root'])
        if webhook:
            people = [store.person(one) for one in addressees]
            mentions = [person['discord_id'] for person in people if person and person['discord_id']]
            owner = store.person(row['owner_id'])
            link = f"{address_for(row['owner_id'], request)}/docket#s{row['id']}"
            background.add_task(notices.send, webhook, server.project_name_of(row['root']),
                                owner['name'] if owner else '', mentions, link)

    @app.post('/v1/targets/{target_id}/stakeholder-questions', response_model=StakeholderQuestion)
    def propose_stakeholder_question(target_id: str, body: StakeholderQuestionIn,
                                     key: Annotated[Key, Depends(as_target)],
                                     background: BackgroundTasks, request: Request) -> dict[str, Any]:
        """A session's question for its project's stakeholders. It waits for
        the owner to send it, unless the project has standing approval; with no
        stakeholders yet, it waits as a draft either way."""
        target = server.owned_target(target_id, key)
        if body.files is not None and server.files is None:
            raise HTTPException(400, 'this server has no place for files')
        if body.wantsFiles and server.files is None:
            raise HTTPException(400, 'this server has no place for files, so it can\'t ask for any')
        root = project_of(target)
        addressees = resolve_addressees(key.person_id, target['machine'], root, body.to)
        goes = bool(addressees) and not store.approves_each(key.person_id, target['machine'], root)
        # One their owner kept before has been looked at. (Only those are served as one.)
        is_new = body.files is not None and body.files.page is not None and body.files.page.template is None
        if is_new and store.shows_new_pages(key.person_id, target['machine'], root):
            goes = False
        question_id = store.add_stakeholder_question(
            key.person_id, target['machine'], root, target_id, title=body.title, context=body.context,
            options=body.options, recommend=body.recommend, addressees=[] if not body.to else addressees,
            state='out' if goes else 'draft', files=None if body.files is None else body.files.model_dump(),
            wants_files=body.wantsFiles)
        row = store.stakeholder_question(question_id)
        if goes:
            store.edit_stakeholder_question(question_id, addressees=addressees)
            row = store.stakeholder_question(question_id)
            send_out(row, background, request)
        else:
            tell(background, key.person_id, row, body.title, 'stakeholder-draft')
            wake_sessions(row)
        stakeholder_changed(row)
        return question_view(row, key.person_id)

    @app.get('/v1/stakeholder-questions', response_model=StakeholderQuestions)
    def list_stakeholder_questions(key: Annotated[Key, Depends(seeing)]) -> dict[str, Any]:
        return {'questions': [question_view(row, key.person_id) for row in store.stakeholder_questions_for(key.person_id)]}

    @app.post('/v1/stakeholder-questions/{question_id}/send', response_model=StakeholderQuestion)
    def send_stakeholder_question(question_id: int, body: StakeholderEditIn, key: Annotated[Key, Depends(managing)],
                                  background: BackgroundTasks, request: Request) -> dict[str, Any]:
        """The owner sends a draft, with any edits."""
        row = owned_question(question_id, key)
        note_address(key.person_id, request)
        if row['state'] != 'draft':
            raise HTTPException(409, f'this question is {row["state"]}, not a draft')
        names = body.to if body.to is not None else names_of(json.loads(row['addressees']))
        addressees = resolve_addressees(key.person_id, row['machine'], row['root'], names)
        if not addressees:
            raise HTTPException(409, 'this project has no stakeholders yet: share it with someone as a stakeholder')
        edits = {name: value for name, value in (('title', body.title), ('context', body.context),
                                                  ('options', body.options), ('recommend', body.recommend))
                 if value is not None}
        store.edit_stakeholder_question(question_id, addressees=addressees, **edits)
        if not store.send_stakeholder_question(question_id, key.person_id):
            raise HTTPException(409, 'this question is no longer a draft')
        row = store.stakeholder_question(question_id)
        send_out(row, background, request)
        stakeholder_changed(row)
        wake_sessions(row)
        return question_view(row, key.person_id)

    @app.post('/v1/stakeholder-questions/{question_id}/withdraw', response_model=StakeholderQuestion)
    def withdraw_stakeholder_question(question_id: int, key: Annotated[Key, Depends(managing)]) -> dict[str, Any]:
        row = owned_question(question_id, key)
        if not store.withdraw_stakeholder_question(question_id, key.person_id):
            raise HTTPException(409, f'this question is {row["state"]}: it can no longer be withdrawn')
        if row['state'] == 'draft':
            wake_sessions(row)
        row = store.stakeholder_question(question_id)
        stakeholder_changed(row)
        return question_view(row, key.person_id)

    @app.post('/v1/stakeholder-questions/{question_id}/answer', response_model=StakeholderQuestion)
    def answer_stakeholder_question(question_id: int, body: StakeholderAnswerIn,
                                    key: Annotated[Key, Depends(answering)],
                                    background: BackgroundTasks) -> dict[str, Any]:
        """A stakeholder's answer, which they may change until the question is
        decided. It goes to the owner, never to a session."""
        row = store.stakeholder_question(question_id)
        if row is None or not is_for(row, key.person_id):
            raise HTTPException(404, 'no such stakeholder question for you')
        if row['state'] != 'out':
            raise HTTPException(409, f'this question is {row["state"]}: it takes no more answers')
        votes = votes_on(row, body)
        if body.choice is None and not body.text.strip() and not votes:
            raise HTTPException(400, 'an answer needs one of the options, some words, or a vote')
        if body.choice is not None and body.choice not in json.loads(row['options']):
            raise HTTPException(400, 'that is not one of the options')
        if not store.answer_stakeholder_question(question_id, key, body.choice, body.text.strip(), votes):
            raise HTTPException(409, 'this question was decided or withdrawn meanwhile')
        person = store.person(key.person_id)
        tell(background, row['owner_id'], row, f'{person["name"] if person else "A stakeholder"} answered: {row["title"]}',
             'stakeholder-answer')
        stakeholder_changed(row)
        return question_view(row, key.person_id)

    @app.post('/v1/stakeholder-questions/{question_id}/opened', response_model=StakeholderQuestion)
    def opened_stakeholder_question(question_id: int, key: Annotated[Key, Depends(seeing)]) -> dict[str, Any]:
        """A stakeholder has it open before them: its owner sees who has."""
        row = store.stakeholder_question(question_id)
        if row is None or not store.sent_to(row, key.person_id):
            raise HTTPException(404, 'no such stakeholder question for you')
        if store.note_opened(question_id, key.person_id):
            stakeholder_changed(row)
        return question_view(row, key.person_id)

    @app.post('/v1/stakeholder-questions/{question_id}/pass-on', response_model=StakeholderQuestion)
    def pass_on_stakeholder_answers(question_id: int, body: StakeholderPassOnIn,
                                    key: Annotated[Key, Depends(managing)]) -> dict[str, Any]:
        """The owner lets the project's sessions read some answers as they are
        now, and have some of the files sent in. The question stays open."""
        row = owned_question(question_id, key)
        if row['state'] != 'out':
            raise HTTPException(409, f'this question is {row["state"]}: only one that is out has answers to pass on')
        given = [one for one in store.stakeholder_answers(question_id) if one['id'] in body.answers]
        words = [{'person': one['person_name'], 'text': words_of(row, one)} for one in given]
        files = [{'id': one['id'], 'person': one['person_name'], 'name': one['name'], 'type': one['type'],
                  'size': one['size'], 'digest': one['digest']}
                 for one in store.uploads_of(question_id) if one['id'] in body.files]
        if (len(given) != len(set(body.answers)) or len(files) != len(set(body.files))
                or not store.pass_on(question_id, body.answers, words, body.note.strip(), key.person_id, files)):
            raise HTTPException(409, 'one of these changed meanwhile, or the question was closed: read it again')
        wake_sessions(row)
        stakeholder_changed(row)
        return question_view(row, key.person_id)

    @app.post('/v1/stakeholder-questions/{question_id}/decide', response_model=StakeholderQuestion)
    def decide_stakeholder_question(question_id: int, body: StakeholderDecideIn,
                                    key: Annotated[Key, Depends(managing)]) -> dict[str, Any]:
        """The owner decides: a stakeholder's answer as given, or their own
        words. The decision goes to every open session of the project, and to
        each that connects later."""
        row = owned_question(question_id, key)
        if row['state'] != 'out':
            raise HTTPException(409, f'this question is {row["state"]}: only one that is out can be decided')
        decision = body.text.strip()
        if body.answer is not None:
            given = next((one for one in store.stakeholder_answers(question_id) if one['id'] == body.answer), None)
            if given is None:
                raise HTTPException(404, 'no such answer to this question: it may have been changed since, so read it again')
            if not decision:
                decision = words_of(row, given)
        if not decision:
            raise HTTPException(400, 'a decision needs an answer to accept or some words')
        if not store.decide_stakeholder_question(question_id, decision, body.answer, key.person_id):
            raise HTTPException(409, 'this question or that answer changed meanwhile: read it again')
        row = owned_question(question_id, key)
        wake_sessions(row)
        stakeholder_changed(row)
        return question_view(row, key.person_id)

    @app.get('/v1/targets/{target_id}/stakeholder-settings', response_model=StakeholderSettings)
    def get_stakeholder_settings(target_id: str, key: Annotated[Key, Depends(managing)],
                                 request: Request) -> dict[str, Any]:
        target, access = server.visible_target(target_id, key)
        if access['role'] != 'owner':
            raise HTTPException(403, "only the project's owner sets how its stakeholder questions go out")
        note_address(key.person_id, request)
        root = project_of(target)
        stakeholders = store.stakeholders_of(key.person_id, target['machine'], root)
        people = [store.person(one) for one in stakeholders]
        return {'approveEach': store.approves_each(key.person_id, target['machine'], root),
                'showNewPages': store.shows_new_pages(key.person_id, target['machine'], root),
                'stakeholders': names_of(stakeholders),
                'discord': store.discord_webhook(key.person_id, target['machine'], root) is not None,
                'unmentioned': [person['name'] for person in people if person and not person['discord_id']]}

    @app.put('/v1/targets/{target_id}/stakeholder-settings', response_model=StakeholderSettings)
    def put_stakeholder_settings(target_id: str, body: StakeholderSettingsIn,
                                 key: Annotated[Key, Depends(managing)], request: Request) -> dict[str, Any]:
        target, access = server.visible_target(target_id, key)
        if access['role'] != 'owner':
            raise HTTPException(403, "only the project's owner sets how its stakeholder questions go out")
        root = project_of(target)
        if body.discordWebhook is not None:
            webhook = body.discordWebhook.strip()
            if webhook and not is_webhook(webhook):
                raise HTTPException(400, "that is not a Discord channel webhook: in the channel's settings,"
                                         ' Integrations, Webhooks, copy its URL (https://discord.com/api/webhooks/...)')
            store.set_discord_webhook(key.person_id, target['machine'], root, webhook or None)
        if body.approveEach is not None:
            store.set_approves_each(key.person_id, target['machine'], root, body.approveEach)
        if body.showNewPages is not None:
            store.set_shows_new_pages(key.person_id, target['machine'], root, body.showNewPages)
        return get_stakeholder_settings(target_id, key, request)

    server.questions = Questions(question_view, stakeholder_changed, tell, upload_view)


def votes_on(row: Any, body: StakeholderAnswerIn) -> list[dict[str, Any]]:
    """An answer's votes and comments, in the files' order, if they are what
    the question asks for."""
    files = {'items': []} if row['files'] is None else json.loads(row['files'])
    said = sorted((one for one in body.votes if one.vote is not None or one.comment.strip()), key=lambda one: one.file)
    if len({one.file for one in said}) != len(said) or any(one.file >= len(files['items']) for one in said):
        raise HTTPException(400, 'the votes are not on the files of this question')
    voted = [one.vote for one in said if one.vote is not None]
    if voted and files['vote'] is None:
        raise HTTPException(400, 'this question asks for no vote')
    if voted and files['vote'] == 'one' and (voted != ['yes'] or body.choice is not None):
        raise HTTPException(400, 'this question asks for one choice')
    if any(one.comment.strip() for one in said) and not files['comments']:
        raise HTTPException(400, 'this question asks for no comments on its files')
    if sum(len(one.comment.strip()) for one in said) + len(body.text.strip()) > LONGEST:
        raise HTTPException(400, f'the comments are too long: at most {LONGEST} characters together')
    return [{'file': one.file, 'vote': one.vote, 'comment': one.comment.strip()} for one in said]


def words_of(row: Any, answer: Any) -> str:
    """An answer as words, for a session: the choice, a line for each file
    said anything of, and what was written about all of it."""
    votes = json.loads(answer['votes'])
    if not votes:
        return ': '.join(part for part in (answer['choice'], answer['text']) if part)
    files = json.loads(row['files'])
    labels = [one['label'] for one in files['items']]
    named = [f'{label} (file {at + 1})' if labels.count(label) > 1 else label for at, label in enumerate(labels)]
    lines = [f"Chose: {answer['choice']}"] if answer['choice'] else []
    if files['vote'] == 'one':
        lines += [f"Chose: {named[one['file']]}" for one in votes if one['vote']]
        lines += [f"About {named[one['file']]}: {one['comment']}" for one in votes if one['comment']]
    elif files['vote'] == 'each':
        said = {one['file']: one for one in votes}
        for at, name in enumerate(named):
            one = said.get(at, {'vote': None, 'comment': ''})
            lines.append(f"{name}: {one['vote'] or 'no vote'}" + (f". {one['comment']}" if one['comment'] else ''))
    else:
        lines += [f"About {named[one['file']]}: {one['comment']}" for one in votes]
    if answer['text']:
        lines.append(f"About all of them: {answer['text']}")
    return '\n'.join(lines)


def passed_view(row: Any) -> dict[str, Any]:
    return {'id': row['id'], 'question': row['question_id'], 'title': row['title'], 'words': json.loads(row['words']),
            'note': row['note'], 'passedAt': row['passed_at'], 'files': json.loads(row['files'])}


def decision_view(store: Store, row: Any) -> dict[str, Any]:
    answered_by = None
    if row['decided_from'] is not None:
        given = next((one for one in store.stakeholder_answers(row['id']) if one['id'] == row['decided_from']), None)
        answered_by = given['person_name'] if given else None
    return {'id': row['id'], 'title': row['title'], 'context': row['context'],
            'options': json.loads(row['options']), 'decision': row['decision'] or '',
            'answeredBy': answered_by, 'decidedAt': row['decided_at']}
