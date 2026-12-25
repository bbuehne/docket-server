"""Sharing a project with a person or a team."""

# No `from __future__ import annotations` here: FastAPI reads these functions'
# parameter types at run time, and several name things local to `add`.
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException

from ..models import KeyRevoked, Share, ShareIn, Shares
from ..store import Key, project_of, same_project
from .server import Server


def add(app: FastAPI, server: Server) -> None:
    store = server.store
    hub = server.hub
    managing = server.managing

    def share_view(row: Any, given: bool) -> dict[str, Any]:
        owner = store.person(row['owner_id'])
        return {'id': row['id'], 'owner': owner['name'] if owner else '',
                'project': server.project_name_of(row['root']),
                'root': row['root'] if given else None, 'machine': row['machine'] if given else None,
                'person': row['person_name'] if given else None, 'team': row['team_name'] if given else None,
                'canAnswer': bool(row['can_answer']), 'straightThrough': bool(row['straight_through']),
                'createdAt': row['created_at'], 'stakeholder': bool(row['stakeholder']),
                'canUpload': bool(row['can_upload'])}

    def received_view(row: Any, person_id: int) -> dict[str, Any]:
        view = share_view(row, given=False)
        if row['person_id'] == person_id:
            view['person'] = store.person(person_id)['name']  # type: ignore[index]
        elif row['team_id'] is not None:
            team = store.team(row['team_id'])
            view['team'] = team['name'] if team else None
        return view

    def sees_differently(row: Any, people: Any) -> None:
        """What a share shows these people has just changed: it was made,
        altered or removed. What its owner sees has not."""
        for person_id in people:
            if person_id != row['owner_id']:
                hub.read_again(person_id)
        server.badges_later(people)

    @app.get('/v1/shares', response_model=Shares)
    def list_shares(key: Annotated[Key, Depends(managing)]) -> dict[str, Any]:
        return {'given': [share_view(row, True) for row in store.shares_given(key.person_id)],
                'received': [received_view(row, key.person_id)
                             for row in store.shares_reaching(key.person_id, stakeholder=None)
                             if row['owner_id'] != key.person_id]}

    @app.post('/v1/shares', response_model=Share)
    def add_share(body: ShareIn, key: Annotated[Key, Depends(managing)]) -> dict[str, Any]:
        if (body.person is None) == (body.team is None):
            raise HTTPException(400, 'share with one person or one team')
        if body.straightThrough and not body.canAnswer:
            raise HTTPException(400, 'answers can go straight through only when answering is shared')
        if body.stakeholder and body.canAnswer:
            raise HTTPException(400, 'a stakeholder share is for stakeholder questions only: it answers nothing else')
        if body.canUpload and not (body.stakeholder and body.person is not None):
            raise HTTPException(400, 'only a stakeholder can be let send files in, and only one person at a time')
        mine = [t for t in store.targets_of(key.person_id)
                if t['machine'] == body.machine and same_project(project_of(t), body.root)]
        if not mine:
            raise HTTPException(404, 'no project of yours with that root on that machine')
        person_id = team_id = None
        if body.person is not None:
            person = store.person_by_name(body.person)
            if person is None:
                raise HTTPException(404, f'no person named {body.person} on this server')
            if person['id'] == key.person_id:
                raise HTTPException(400, 'it is already yours')
            person_id = person['id']
        else:
            if store.team(body.team) is None or store.membership(body.team, key.person_id) is None:  # type: ignore[arg-type]
                raise HTTPException(404, 'no such team of yours')
            team_id = body.team
        share_id = store.add_share(key.person_id, body.machine, project_of(mine[0]), person_id=person_id,
                                   team_id=team_id, can_answer=body.canAnswer, straight_through=body.straightThrough,
                                   stakeholder=body.stakeholder, can_upload=body.canUpload)
        if not body.stakeholder:
            server.wake_sessions_of(key.person_id)  # Whose devices may answer may have changed.
        row = next((one for one in store.shares_given(key.person_id) if one['id'] == share_id), None)
        if row is None:
            raise HTTPException(409, 'this share was removed at that moment: share it again')
        sees_differently(row, store.people_of_share(row))
        return share_view(row, True)

    @app.post('/v1/shares/{share_id}/remove', response_model=KeyRevoked)
    def remove_share(share_id: int, key: Annotated[Key, Depends(managing)]) -> dict[str, Any]:
        row = store.share(share_id)
        # The owner removes any share of theirs; a person may leave one made to them.
        if row is None or (row['owner_id'] != key.person_id and row['person_id'] != key.person_id):
            raise HTTPException(404, 'no such share')
        reached = store.people_of_share(row)
        store.remove_share(share_id, by=key.person_id)
        if row['can_answer']:
            server.wake_sessions_of(row['owner_id'])
        sees_differently(row, reached)
        return {'revoked': True}
