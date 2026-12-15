"""Teams: give a group of people the same apps in one go (iteration F8).

A team has people and app roles. Everyone in it can open each of its apps with at least the
team's role. A person's effective role in an app is the highest of the role given to them
directly and every team's role, by the order the app's manifest lists its roles
(`apps.recompute`). Changes are pushed to the apps like any other access change
(`jobs.user_changed`), so they apply within seconds.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from . import apps, jobs
from .db import now
from .ids import new_id


class TeamProblem(Exception):
    """A change that can't be made; the message says why, in words."""


def get(conn: sqlite3.Connection, account_id: str, team_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM teams WHERE id = ? AND account_id = ?", (team_id, account_id)
    ).fetchone()
    return row


def _name_free(conn: sqlite3.Connection, account_id: str, name: str, team_id: str | None = None) -> None:
    clash = conn.execute(
        "SELECT id FROM teams WHERE account_id = ? AND lower(name) = lower(?) AND id != ?",
        (account_id, name, team_id or ""),
    ).fetchone()
    if clash:
        raise TeamProblem(f"There's already a team called {name}")


def create(conn: sqlite3.Connection, account_id: str, name: str, description: str = "") -> str:
    name = name.strip()
    _name_free(conn, account_id, name)
    team_id = new_id("team")
    conn.execute(
        "INSERT INTO teams (id, account_id, name, description, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (team_id, account_id, name, description.strip(), now(), now()),
    )
    return team_id


def update(conn: sqlite3.Connection, team: sqlite3.Row, name: str, description: str) -> None:
    name = name.strip()
    _name_free(conn, team["account_id"], name, team["id"])
    conn.execute(
        "UPDATE teams SET name = ?, description = ?, updated_at = ? WHERE id = ?",
        (name, description.strip(), now(), team["id"]),
    )


def _members(conn: sqlite3.Connection, team_id: str) -> list[str]:
    return [
        r["user_id"] for r in conn.execute("SELECT user_id FROM team_members WHERE team_id = ?", (team_id,))
    ]


def _app_ids(conn: sqlite3.Connection, team_id: str) -> list[str]:
    return [r["app_id"] for r in conn.execute("SELECT app_id FROM team_grants WHERE team_id = ?", (team_id,))]


def _refresh(conn: sqlite3.Connection, account_id: str, user_ids: list[str], app_ids: list[str]) -> int:
    """Work out each person's role again in each app, and tell the apps whose answer changed.
    Returns how many people's access changed."""
    changed_people = 0
    for user_id in dict.fromkeys(user_ids):
        changed: list[str] = []
        for app_id in dict.fromkeys(app_ids):
            app = conn.execute("SELECT * FROM apps WHERE id = ?", (app_id,)).fetchone()
            if app is None:
                continue
            before = conn.execute(
                "SELECT role FROM grants WHERE user_id = ? AND app_id = ?", (user_id, app_id)
            ).fetchone()
            after = apps.recompute(conn, user_id, app)
            if (before["role"] if before else None) != after:
                changed.append(app_id)
        if changed:
            jobs.user_changed(conn, user_id, account_id, changed)
            changed_people += 1
    return changed_people


def set_members(conn: sqlite3.Connection, team: sqlite3.Row, user_ids: list[str]) -> dict[str, list[str]]:
    """Make the team's people exactly these. Returns who was added and removed."""
    wanted = list(dict.fromkeys(user_ids))
    for user_id in wanted:
        row = conn.execute("SELECT account_id FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None or row["account_id"] != team["account_id"]:
            raise TeamProblem("Everyone in a team must be someone in this account")
    now_in = _members(conn, team["id"])
    added = [u for u in wanted if u not in now_in]
    removed = [u for u in now_in if u not in wanted]
    for user_id in added:
        conn.execute(
            "INSERT INTO team_members (team_id, user_id, created_at) VALUES (?, ?, ?)",
            (team["id"], user_id, now()),
        )
    for user_id in removed:
        conn.execute("DELETE FROM team_members WHERE team_id = ? AND user_id = ?", (team["id"], user_id))
    _refresh(conn, team["account_id"], added + removed, _app_ids(conn, team["id"]))
    return {"added": added, "removed": removed}


def add_member(conn: sqlite3.Connection, team: sqlite3.Row, user_id: str) -> None:
    if user_id not in _members(conn, team["id"]):
        set_members(conn, team, [*_members(conn, team["id"]), user_id])


def set_app(conn: sqlite3.Connection, team: sqlite3.Row, app: sqlite3.Row, role: str) -> None:
    if role not in apps.manifest_of(app).role_ids():
        raise TeamProblem(f"{app['name']} has no role {role!r}")
    conn.execute(
        "INSERT INTO team_grants (team_id, app_id, role, created_at) VALUES (?, ?, ?, ?)"
        " ON CONFLICT (team_id, app_id) DO UPDATE SET role = excluded.role",
        (team["id"], app["id"], role, now()),
    )
    _refresh(conn, team["account_id"], _members(conn, team["id"]), [app["id"]])


def remove_app(conn: sqlite3.Connection, team: sqlite3.Row, app: sqlite3.Row) -> None:
    conn.execute("DELETE FROM team_grants WHERE team_id = ? AND app_id = ?", (team["id"], app["id"]))
    _refresh(conn, team["account_id"], _members(conn, team["id"]), [app["id"]])


def delete(conn: sqlite3.Connection, team: sqlite3.Row) -> None:
    people, app_ids = _members(conn, team["id"]), _app_ids(conn, team["id"])
    conn.execute("DELETE FROM teams WHERE id = ?", (team["id"],))
    _refresh(conn, team["account_id"], people, app_ids)


def public(conn: sqlite3.Connection, team: sqlite3.Row) -> dict[str, Any]:
    people = conn.execute(
        "SELECT u.id, u.name, u.email FROM team_members tm JOIN users u ON u.id = tm.user_id"
        " WHERE tm.team_id = ? ORDER BY lower(coalesce(nullif(u.name, ''), u.email))",
        (team["id"],),
    ).fetchall()
    granted = []
    for r in conn.execute(
        "SELECT a.*, tg.role AS team_role FROM team_grants tg JOIN apps a ON a.id = tg.app_id"
        " JOIN account_apps aa ON aa.app_id = a.id AND aa.account_id = ?"
        " WHERE tg.team_id = ? AND a.status = 'installed' ORDER BY a.name",
        (team["account_id"], team["id"]),
    ):
        roles = apps.manifest_of(r).roles
        granted.append(
            {
                "slug": r["slug"],
                "name": r["name"],
                "role": r["team_role"],
                "role_name": next((x.name for x in roles if x.id == r["team_role"]), r["team_role"]),
            }
        )
    return {
        "id": team["id"],
        "name": team["name"],
        "description": team["description"],
        "people": [{"id": p["id"], "name": p["name"], "email": p["email"]} for p in people],
        "apps": granted,
        "created_at": team["created_at"],
        "updated_at": team["updated_at"],
    }


def listing(conn: sqlite3.Connection, account_id: str) -> list[dict[str, Any]]:
    return [
        public(conn, row)
        for row in conn.execute(
            "SELECT * FROM teams WHERE account_id = ? ORDER BY lower(name)", (account_id,)
        )
    ]


def of_user(conn: sqlite3.Connection, user_id: str) -> list[dict[str, str]]:
    return [
        {"id": r["id"], "name": r["name"]}
        for r in conn.execute(
            "SELECT t.id, t.name FROM teams t JOIN team_members tm ON tm.team_id = t.id"
            " WHERE tm.user_id = ? ORDER BY lower(t.name)",
            (user_id,),
        )
    ]
