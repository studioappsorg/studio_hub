"""/_hub/teams: owners and admins give a group of people the same apps in one go (iteration F8).
The rules are in teams.py; the screens are web/src/pages/Teams.tsx."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Path, Request, Response
from pydantic import Field

from .. import apps, audit, teams
from ..db import transaction
from ..deps import Admin, Db
from ..errors import ProblemError, not_found
from ..schemas import Strict

router = APIRouter(prefix="/teams", tags=["Teams"])

TeamId = Annotated[str, Path(pattern=r"^team_[0-9A-Z]{26}$")]
Slug = Annotated[str, Path(pattern=r"^[a-z][a-z0-9-]{1,30}$")]


class TeamIn(Strict):
    name: Annotated[str, Field(min_length=1, max_length=60)]
    description: Annotated[str, Field(max_length=300)] = ""


class People(Strict):
    people: Annotated[list[Annotated[str, Field(max_length=40)]], Field(max_length=500)]


class TeamRole(Strict):
    role: Annotated[str, Field(min_length=1, max_length=40)]


def _team(conn: Db, admin: Admin, team_id: str) -> Any:
    row = teams.get(conn, admin.account_id, team_id)
    if row is None:
        raise not_found("Team", team_id)
    return row


def _app(conn: Db, admin: Admin, slug: str) -> Any:
    app = apps.app_by_slug(conn, admin.account_id, slug)
    if app is None:
        raise ProblemError(
            422, "unknown-app", "That app isn't available in this account", f"No app {slug!r}."
        )
    return app


def _problem(exc: teams.TeamProblem) -> ProblemError:
    return ProblemError(422, "team", str(exc), None)


def _record(
    request: Request, conn: Db, admin: Admin, team_id: str, action: str, summary: str, **details: Any
) -> None:
    audit.record(
        conn, account_id=admin.account_id, actor=audit.actor_for(request, admin), kind="access",
        action=action,
        summary=summary, target_type="team", target_id=team_id, details=details or None, request=request,
    )  # fmt: skip


@router.get("", summary="The account's teams, with their people and apps")
def list_teams(conn: Db, admin: Admin) -> dict[str, Any]:
    return {"data": teams.listing(conn, admin.account_id)}


@router.post("", status_code=201, summary="Make a team")
def create(body: TeamIn, request: Request, conn: Db, admin: Admin) -> dict[str, Any]:
    try:
        with transaction(conn):
            team_id = teams.create(conn, admin.account_id, body.name, body.description)
            _record(request, conn, admin, team_id, "team.created", f"Made the team {body.name.strip()}")
    except teams.TeamProblem as exc:
        raise _problem(exc) from exc
    return teams.public(conn, _team(conn, admin, team_id))


@router.get("/{team_id}", summary="A team")
def get(team_id: TeamId, conn: Db, admin: Admin) -> dict[str, Any]:
    return teams.public(conn, _team(conn, admin, team_id))


@router.put("/{team_id}", summary="Rename a team or change its description")
def update(team_id: TeamId, body: TeamIn, request: Request, conn: Db, admin: Admin) -> dict[str, Any]:
    try:
        with transaction(conn):
            team = _team(conn, admin, team_id)
            teams.update(conn, team, body.name, body.description)
            if team["name"] != body.name.strip():
                _record(
                    request,
                    conn,
                    admin,
                    team_id,
                    "team.renamed",
                    f"Renamed the team {team['name']} to {body.name}",
                )
    except teams.TeamProblem as exc:
        raise _problem(exc) from exc
    return teams.public(conn, _team(conn, admin, team_id))


@router.delete(
    "/{team_id}", status_code=204, summary="Delete a team; its people keep only their other access"
)
def delete(team_id: TeamId, request: Request, conn: Db, admin: Admin) -> Response:
    with transaction(conn):
        team = _team(conn, admin, team_id)
        teams.delete(conn, team)
        _record(request, conn, admin, team_id, "team.deleted", f"Deleted the team {team['name']}")
    return Response(status_code=204)


@router.put("/{team_id}/people", summary="Set who's in the team")
def set_people(team_id: TeamId, body: People, request: Request, conn: Db, admin: Admin) -> dict[str, Any]:
    try:
        with transaction(conn):
            team = _team(conn, admin, team_id)
            if admin.role != "owner":
                owners = conn.execute(
                    "SELECT id FROM users WHERE account_id = ? AND role IN ('owner', 'admin') AND id != ?",
                    (admin.account_id, admin.user_id),
                ).fetchall()
                touched = set(body.people) ^ {p["id"] for p in teams.public(conn, team)["people"]}
                if touched & {o["id"] for o in owners}:
                    raise teams.TeamProblem(
                        "Only the account owner can change the owner's or an admin's teams"
                    )
            change = teams.set_members(conn, team, body.people)
            for user_id in change["added"]:
                words = f"Added someone to the team {team['name']}"
                _record(request, conn, admin, team_id, "team.person_added", words, user=user_id)
            for user_id in change["removed"]:
                words = f"Took someone out of the team {team['name']}"
                _record(request, conn, admin, team_id, "team.person_removed", words, user=user_id)
    except teams.TeamProblem as exc:
        raise _problem(exc) from exc
    return teams.public(conn, _team(conn, admin, team_id))


@router.put("/{team_id}/apps/{slug}", summary="Give the team an app, with a role")
def set_app(
    team_id: TeamId, slug: Slug, body: TeamRole, request: Request, conn: Db, admin: Admin
) -> dict[str, Any]:
    try:
        with transaction(conn):
            team, app = _team(conn, admin, team_id), _app(conn, admin, slug)
            teams.set_app(conn, team, app, body.role)
            role = next((r.name for r in apps.manifest_of(app).roles if r.id == body.role), body.role)
            words = f"The team {team['name']} can open {app['name']} as {role}"
            _record(request, conn, admin, team_id, "team.app_granted", words, app=slug, role=body.role)
    except teams.TeamProblem as exc:
        raise _problem(exc) from exc
    return teams.public(conn, _team(conn, admin, team_id))


@router.delete("/{team_id}/apps/{slug}", summary="Take an app away from the team")
def remove_app(team_id: TeamId, slug: Slug, request: Request, conn: Db, admin: Admin) -> dict[str, Any]:
    with transaction(conn):
        team, app = _team(conn, admin, team_id), _app(conn, admin, slug)
        teams.remove_app(conn, team, app)
        words = f"The team {team['name']} can no longer open {app['name']}"
        _record(request, conn, admin, team_id, "team.app_removed", words, app=slug)
    return teams.public(conn, _team(conn, admin, team_id))
