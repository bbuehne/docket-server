"""Teams. A team's admin manages its members and default retention. Nothing here
shows anyone's sessions: those stay their owner's, until shared."""

# No `from __future__ import annotations` here: FastAPI reads these functions'
# parameter types at run time, and several name things local to `add`.
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException

from ..models import Team, TeamMemberIn, TeamRemoveIn, TeamRetentionIn, Teams
from ..store import Key
from .server import Server


def add(app: FastAPI, server: Server) -> None:
    store = server.store
    managing = server.managing

    def team_view(team: Any, person_id: int) -> dict[str, Any]:
        mine = store.membership(team['id'], person_id)
        return {'id': team['id'], 'name': team['name'], 'retentionDays': team['retention_days'],
                'admin': bool(mine and mine['is_admin']),
                'members': [{'name': row['name'], 'admin': bool(row['is_admin'])} for row in store.members_of(team['id'])]}

    def my_team(team_id: int, key: Key, admin: bool) -> Any:
        team = store.team(team_id)
        mine = None if team is None else store.membership(team_id, key.person_id)
        # A team one isn't in answers as missing, as others' targets do.
        if team is None or mine is None:
            raise HTTPException(404, 'no such team')
        if admin and not mine['is_admin']:
            raise HTTPException(403, 'only a team admin can do this')
        return team

    def sees_differently(team_id: int, person_id: int) -> None:
        """In or out of a team, a person sees other shared projects at once, and
        the sessions they may now answer, or no longer, learn of their devices."""
        server.hub.read_again(person_id)
        server.badges_later([person_id])
        for owner in store.owners_answered_by_team(team_id):
            server.wake_sessions_of(owner)

    @app.get('/v1/teams', response_model=Teams)
    def list_teams(key: Annotated[Key, Depends(managing)]) -> dict[str, Any]:
        return {'teams': [team_view(team, key.person_id) for team in store.teams_of(key.person_id)]}

    @app.put('/v1/teams/{team_id}/members', response_model=Team)
    def set_team_member(team_id: int, body: TeamMemberIn, key: Annotated[Key, Depends(managing)]) -> dict[str, Any]:
        team = my_team(team_id, key, admin=True)
        person = store.person_by_name(body.person)
        if person is None:
            raise HTTPException(404, f'no person named {body.person} on this server')
        current = store.membership(team_id, person['id'])
        if current is not None and current['is_admin'] and not body.admin and store.admins_of(team_id) == 1:
            raise HTTPException(409, 'a team keeps at least one admin: make another admin first')
        store.set_member(team_id, person['id'], body.admin, by=key.person_id)
        if current is None:
            sees_differently(team_id, person['id'])
        return team_view(team, key.person_id)

    @app.post('/v1/teams/{team_id}/members/remove', response_model=Team)
    def remove_team_member(team_id: int, body: TeamRemoveIn, key: Annotated[Key, Depends(managing)]) -> dict[str, Any]:
        person = store.person_by_name(body.person)
        leaving = person is not None and person['id'] == key.person_id
        # Anyone may leave a team; only an admin removes someone else.
        team = my_team(team_id, key, admin=not leaving)
        current = None if person is None else store.membership(team_id, person['id'])
        if person is None or current is None:
            raise HTTPException(404, f'{body.person} is not in this team')
        if current['is_admin'] and store.admins_of(team_id) == 1:
            raise HTTPException(409, 'a team keeps at least one admin: make another admin first')
        store.remove_member(team_id, person['id'], by=key.person_id)
        sees_differently(team_id, person['id'])
        return team_view(team, key.person_id) if not leaving else {
            'id': team['id'], 'name': team['name'], 'retentionDays': team['retention_days'], 'admin': False,
            'members': []}

    @app.put('/v1/teams/{team_id}/retention', response_model=Team)
    def set_team_retention(team_id: int, body: TeamRetentionIn, key: Annotated[Key, Depends(managing)]) -> dict[str, Any]:
        my_team(team_id, key, admin=True)
        store.set_team_retention(team_id, body.days, by=key.person_id)
        return team_view(store.team(team_id), key.person_id)
