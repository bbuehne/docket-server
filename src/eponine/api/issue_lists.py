"""Issue lists: what a tool's issue ids mean, for programs that show them.

A tool publishes the ids, titles and states of one project's issues; its
person's other programs read them, so an id in a document can show its title.
Eponine keeps the newest list and nothing older. It is not part of the docket:
nothing here notifies or is answered, no share carries it, and the keys that
publish and read lists do that and nothing else."""

# No `from __future__ import annotations` here: FastAPI reads these functions'
# parameter types at run time, and several name things local to `add`.
import datetime
import hashlib
import json
import threading
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Path, Response

from ..models import IssueList, IssueListDeleted, IssueListIn, IssueLists, IssueListTaken, PROJECT_ID_PATTERN
from ..store import Key
from .server import Server

#: How far ahead of this server's clock a list may say it is from.
CLOCKS_DIFFER = 300.0
#: More than anyone needs, and a bound on what one key can store.
MOST_LISTS = 100

ProjectId = Annotated[str, Path(pattern=PROJECT_ID_PATTERN, max_length=100)]


def seconds(as_of: str) -> float:
    return datetime.datetime.fromisoformat(as_of).timestamp()


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()


def add(app: FastAPI, server: Server) -> None:
    store = server.store
    # Held from looking at the list there is to replacing it.
    replacing = threading.Lock()

    @app.put('/v1/issue-lists/{project}', response_model=IssueListTaken)
    def publish(project: ProjectId, body: IssueListIn,
                key: Annotated[Key, Depends(server.publishing_lists)]) -> dict[str, Any]:
        as_of = seconds(body.asOf)
        if as_of > store.now() + CLOCKS_DIFFER:
            raise HTTPException(400, 'asOf is in the future by this server\'s clock: check the clock of the machine '
                                     'that publishes')
        said = body.model_dump()
        content = digest({name: value for name, value in said.items() if name != 'asOf'})
        with replacing:
            before = store.issue_list(key.person_id, project)
            if before is None and len(store.issue_lists(key.person_id)) >= MOST_LISTS:
                raise HTTPException(409, f'at most {MOST_LISTS} issue lists are kept: delete one first')
            if before is not None and as_of < before['as_of']:
                raise HTTPException(409, 'a newer list is already here')
            store.set_issue_list(key, project, body.name, as_of, said, content, is_new=before is None)
        changed = before is None or before['content'] != content
        if changed:
            server.hub.publish_lists(key.person_id, {'project': project})
        return {'project': project, 'changed': changed}

    @app.delete('/v1/issue-lists/{project}', response_model=IssueListDeleted)
    def delete(project: ProjectId, key: Annotated[Key, Depends(server.publishing_lists)]) -> dict[str, Any]:
        """Deleting one that isn't there is no mistake: it may be a retry."""
        with replacing:
            was_there = store.delete_issue_list(key, project)
        if was_there:
            server.hub.publish_lists(key.person_id, {'project': project})
        return {'deleted': True}

    @app.get('/v1/issue-lists', response_model=IssueLists)
    def list_them(key: Annotated[Key, Depends(server.reading_lists)]) -> dict[str, Any]:
        return {'lists': [{'project': row['project'], 'name': row['name'], 'asOf': row['as_of_text']}
                          for row in store.issue_lists(key.person_id)]}

    @app.get('/v1/issue-lists/{project}', response_model=IssueList)
    def read(project: ProjectId, response: Response, key: Annotated[Key, Depends(server.reading_lists)],
             if_none_match: Annotated[str | None, Header()] = None) -> Any:
        row = store.issue_list(key.person_id, project)
        if row is None:
            raise HTTPException(404, 'no issue list for that project')
        said = json.loads(row['body'])
        tag = f'"{digest(said)[:32]}"'
        headers = {'ETag': tag, 'Cache-Control': 'private, no-cache'}
        # A proxy that compresses marks the tag weak (W/); it is the same list.
        known = [one.strip().removeprefix('W/') for one in (if_none_match or '').split(',')]
        if tag in known or known == ['*']:
            return Response(status_code=304, headers=headers)
        response.headers.update(headers)
        return {'project': project, **said}
