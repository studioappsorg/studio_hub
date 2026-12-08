"""History (the audit log) and signed-in devices (design §10, iteration F1)."""

from __future__ import annotations

import csv
import io
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request, Response

from .. import accounts, audit, jobs
from ..db import transaction
from ..deps import Admin, Db, Person
from ..errors import ProblemError, not_found
from ..schemas import Strict
from .users import _target

router = APIRouter(tags=["History and devices"])

Kind = Annotated[
    str | None, Query(pattern=r"^(sign-in|people|access|apps|backups|settings|security|account|automations)$")
]
Moment = Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}-\d{2}(T[\d:.]+Z?)?$")]


@router.get("/history", summary="Every change made in this account, newest first")
def history(
    conn: Db,
    admin: Admin,
    actor: Annotated[str | None, Query(max_length=60)] = None,
    kind: Kind = None,
    since: Moment = None,
    until: Moment = None,
    before: Annotated[str | None, Query(max_length=60)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    """`since` and `until` are dates (or moments) in UTC; `until` is not included. Pass the last
    entry's id as `before` for the next page, or use `offset`. `total` is how many match."""
    rows = audit.entries(
        conn,
        admin.account_id,
        actor=actor,
        kind=kind,
        since=since,
        until=until,
        before=before,
        limit=limit + 1,
        offset=offset,
    )
    total = audit.count(conn, admin.account_id, actor=actor, kind=kind, since=since, until=until)
    more = len(rows) > limit
    rows = rows[:limit]
    return {
        "data": [audit.public(r) for r in rows],
        "next": rows[-1]["id"] if more and rows else None,
        "total": total,
    }


@router.get("/history.csv", summary="History as a spreadsheet file")
def history_csv(
    request: Request,
    conn: Db,
    admin: Admin,
    actor: Annotated[str | None, Query(max_length=60)] = None,
    kind: Kind = None,
    since: Moment = None,
    until: Moment = None,
) -> Response:
    rows = audit.entries(
        conn, admin.account_id, actor=actor, kind=kind, since=since, until=until, limit=100_000
    )
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["When (UTC)", "Who", "Kind", "What happened", "Device", "IP address"])
    for row in rows:
        entry = audit.public(row)
        writer.writerow(
            [
                entry["at"],
                _safe(entry["actor"]["name"]),
                entry["kind"],
                _safe(entry["summary"]),
                entry["device"],
                entry["ip"],
            ]
        )
    audit.note(conn, request, admin, "account", "history.exported", "Downloaded History")
    account = conn.execute("SELECT username FROM accounts WHERE id = ?", (admin.account_id,)).fetchone()
    return Response(
        "﻿" + out.getvalue(),  # the mark tells Excel it's UTF-8
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{account["username"]}-history.csv"'},
    )


def _safe(value: str) -> str:
    """Spreadsheets treat a cell starting with = + - @ as a formula; make it plain text."""
    return f"'{value}" if value[:1] in ("=", "+", "-", "@") else value


# ---------------------------------------------------------------------------
# Signed-in devices


def _devices(conn: Db, user_id: str, current: str = "") -> list[dict[str, Any]]:
    return [{**s, "current": s["id"] == current} for s in accounts.list_sessions(conn, user_id)]


@router.get("/me/sessions", summary="Where you're signed in")
def my_sessions(conn: Db, person: Person) -> dict[str, Any]:
    user = accounts.get_user(conn, person.user_id)
    assert user is not None
    chosen = user["new_device_email"]
    return {
        "data": _devices(conn, person.user_id, person.session_id),
        "new_device_email": bool(chosen) if chosen is not None else person.role in ("owner", "admin"),
    }


@router.delete("/me/sessions/{session_id}", status_code=204, summary="Sign out one of your devices")
def end_my_session(session_id: str, request: Request, conn: Db, person: Person) -> None:
    if session_id == person.session_id:
        raise ProblemError(409, "this-device", "That's this device", "Use Sign out instead.")
    with transaction(conn):
        device = next(
            (s["device"] for s in accounts.list_sessions(conn, person.user_id) if s["id"] == session_id), ""
        )
        if not accounts.end_session_by_id(conn, person.user_id, session_id):
            raise not_found("Session", session_id)
        jobs.sessions_ended(conn, person.user_id, person.account_id)
        audit.note(
            conn,
            request,
            person,
            "security",
            "session.ended",
            f"Signed out {device or 'a device'}",
            target_type="user",
            target_id=person.user_id,
            in_transaction=True,
        )


@router.post("/me/sessions/end-others", status_code=204, summary="Sign out every device but this one")
def end_my_other_sessions(request: Request, conn: Db, person: Person) -> None:
    with transaction(conn):
        gone = conn.execute(
            "DELETE FROM sessions WHERE user_id = ? AND id != ?", (person.user_id, person.session_id)
        ).rowcount
        if gone:
            jobs.sessions_ended(conn, person.user_id, person.account_id)
            audit.note(
                conn,
                request,
                person,
                "security",
                "session.ended_others",
                f"Signed out {gone} other device{'s' if gone != 1 else ''}",
                target_type="user",
                target_id=person.user_id,
                in_transaction=True,
            )


class NewDeviceEmail(Strict):
    on: bool


@router.put("/me/new-device-email", summary="Email me when I sign in from a new device")
def set_new_device_email(body: NewDeviceEmail, request: Request, conn: Db, person: Person) -> dict[str, Any]:
    with transaction(conn):
        conn.execute("UPDATE users SET new_device_email = ? WHERE id = ?", (int(body.on), person.user_id))
        audit.note(
            conn,
            request,
            person,
            "security",
            "new_device_email.changed",
            "Turned on new sign-in emails" if body.on else "Turned off new sign-in emails",
            in_transaction=True,
        )
    return {"new_device_email": body.on}


@router.get("/users/{user_id}/sessions", summary="Where someone is signed in")
def user_sessions(user_id: str, conn: Db, admin: Admin) -> dict[str, Any]:
    row = accounts.get_user(conn, user_id)
    if row is None or row["account_id"] != admin.account_id:
        raise not_found("User", user_id)
    return {"data": _devices(conn, user_id)}


@router.delete(
    "/users/{user_id}/sessions/{session_id}", status_code=204, summary="Sign someone out of a device"
)
def end_user_session(user_id: str, session_id: str, request: Request, conn: Db, admin: Admin) -> None:
    with transaction(conn):
        row = _target(conn, admin, user_id)  # the same rules as changing them
        device = next(
            (s["device"] for s in accounts.list_sessions(conn, user_id) if s["id"] == session_id), ""
        )
        if not accounts.end_session_by_id(conn, user_id, session_id):
            raise not_found("Session", session_id)
        jobs.sessions_ended(conn, user_id, admin.account_id)
        audit.note(
            conn,
            request,
            admin,
            "security",
            "session.ended",
            f"Signed {row['name'] or row['email']} out of {device or 'a device'}",
            target_type="user",
            target_id=user_id,
            in_transaction=True,
        )
