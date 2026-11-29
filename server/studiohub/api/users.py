"""/_hub/users: the account's people, their account role, and which apps they may open.

Owners and admins manage users. Admins manage members; only the owner manages admins.
Nobody changes, suspends or removes themselves or the owner here.
"""

from __future__ import annotations

import sqlite3
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request
from pydantic import EmailStr, Field

from .. import accounts, apps, imports, jobs, links, messages
from ..config import Settings
from ..db import transaction
from ..deps import Admin, Db
from ..errors import ProblemError, not_found
from ..ids import new_id
from ..schemas import Strict, normalise_email
from ..security import SafeMailer
from ..tenancy import account_url

router = APIRouter(prefix="/users", tags=["Users"])

AssignableRole = Literal["admin", "member"]


class GrantIn(Strict):
    app: Annotated[str, Field(min_length=1, max_length=40)]
    role: Annotated[str, Field(min_length=1, max_length=40)]


class Invite(Strict):
    email: EmailStr
    name: Annotated[str, Field(max_length=200)] = ""
    role: AssignableRole = "member"
    grants: Annotated[list[GrantIn], Field(default_factory=list, max_length=50)]


class UserPatch(Strict):
    name: Annotated[str | None, Field(max_length=200)] = None
    role: AssignableRole | None = None
    status: Literal["active", "suspended"] | None = None


class GrantRole(Strict):
    role: Annotated[str, Field(min_length=1, max_length=40)]


def _user_body(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    body = accounts.public_user(row)
    body["grants"] = apps.grants_for_user(conn, row["id"])
    body["moved_from"] = imports.pending_for(conn, row["id"])
    return body


def _target(conn: sqlite3.Connection, admin: accounts.Session, user_id: str) -> sqlite3.Row:
    """A user of the admin's account whom the admin may manage."""
    row = accounts.get_user(conn, user_id)
    if row is None or row["account_id"] != admin.account_id:
        raise not_found("User", user_id)
    if row["id"] == admin.user_id:
        raise ProblemError(403, "forbidden", "You can't change your own access here", None)
    if row["role"] == "owner":
        raise ProblemError(403, "forbidden", "The account owner can't be changed here", None)
    if row["role"] == "admin" and admin.role != "owner":
        raise ProblemError(403, "forbidden", "Only the account owner can change admins", None)
    return row


def _app(conn: sqlite3.Connection, account_id: str, slug: str) -> sqlite3.Row:
    app = apps.app_by_slug(conn, account_id, slug)
    if app is None:
        raise ProblemError(
            422, "unknown-app", "That app isn't available in this account", f"No app {slug!r}."
        )
    return app


def send_invite(request: Request, conn: sqlite3.Connection, user: sqlite3.Row, inviter: str) -> str | None:
    """Email the invite. Returns what went wrong, if the email couldn't be sent."""
    settings: Settings = request.app.state.settings
    mailer: SafeMailer = request.app.state.mailer
    account = conn.execute("SELECT * FROM accounts WHERE id = ?", (user["account_id"],)).fetchone()
    with transaction(conn):
        token = links.create(conn, user["id"], "invite")
    link = f"{account_url(settings, account)}/invite/{token}"
    return mailer.deliver(
        messages.invite(
            to=user["email"], name=user["name"], inviter=inviter, account=account["display_name"], link=link
        )
    )


@router.get("", summary="Everyone in the account")
def list_users(conn: Db, admin: Admin) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT u.*, r.role FROM users u JOIN account_roles r ON r.user_id = u.id"
        " WHERE u.account_id = ? ORDER BY CASE r.role WHEN 'owner' THEN 0 WHEN 'admin' THEN 1 ELSE 2 END,"
        " lower(u.name), u.email",
        (admin.account_id,),
    ).fetchall()
    return {"data": [_user_body(conn, r) for r in rows]}


@router.post("", status_code=201, summary="Invite someone")
def invite(body: Invite, request: Request, conn: Db, admin: Admin) -> dict[str, Any]:
    """Creates the user as invited and emails them a link to choose a password."""
    if body.role == "admin" and admin.role != "owner":
        raise ProblemError(403, "forbidden", "Only the account owner can add admins", None)
    email = normalise_email(body.email)
    with transaction(conn):
        taken = conn.execute(
            "SELECT 1 FROM users WHERE account_id = ? AND email = ?", (admin.account_id, email)
        ).fetchone()
        if taken:
            raise ProblemError(
                409, "email-taken", "That person is already here", f"{email} is already a user."
            )
        user_id = accounts.create_user(
            conn, account_id=admin.account_id, email=email, name=body.name, role=body.role, password=None
        )
        for grant in body.grants:
            try:
                apps.set_grant(conn, user_id, _app(conn, admin.account_id, grant.app), grant.role)
            except ValueError as exc:
                raise ProblemError(422, "unknown-role", "That role doesn't exist", str(exc)) from exc
    user = accounts.get_user(conn, user_id)
    assert user is not None
    problem = send_invite(request, conn, user, admin.name or admin.email)
    return {**_user_body(conn, user), "email_problem": problem}


@router.get("/{user_id}", summary="One user")
def get_user(user_id: str, conn: Db, admin: Admin) -> dict[str, Any]:
    row = accounts.get_user(conn, user_id)
    if row is None or row["account_id"] != admin.account_id:
        raise not_found("User", user_id)
    return _user_body(conn, row)


@router.patch("/{user_id}", summary="Change a user's name, account role or status")
def update_user(user_id: str, body: UserPatch, conn: Db, admin: Admin) -> dict[str, Any]:
    """Suspending someone ends their sessions at once."""
    with transaction(conn):
        row = _target(conn, admin, user_id)
        if body.name is not None:
            conn.execute("UPDATE users SET name = ? WHERE id = ?", (body.name, user_id))
        if body.role is not None:
            if body.role == "admin" and admin.role != "owner":
                raise ProblemError(403, "forbidden", "Only the account owner can make admins", None)
            conn.execute("UPDATE account_roles SET role = ? WHERE user_id = ?", (body.role, user_id))
        if body.status is not None and body.status != row["status"]:
            if row["status"] == "invited":
                raise ProblemError(409, "invited", "They haven't accepted their invite yet", None)
            conn.execute("UPDATE users SET status = ? WHERE id = ?", (body.status, user_id))
            if body.status == "suspended":
                conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        if body.name is not None or body.status is not None:
            jobs.user_changed(conn, user_id, admin.account_id)
    updated = accounts.get_user(conn, user_id)
    assert updated is not None
    return _user_body(conn, updated)


@router.delete("/{user_id}", status_code=204, summary="Remove a user")
def remove_user(user_id: str, conn: Db, admin: Admin) -> None:
    with transaction(conn):
        _target(conn, admin, user_id)
        had = [r["app_id"] for r in conn.execute("SELECT app_id FROM grants WHERE user_id = ?", (user_id,))]
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        jobs.user_changed(conn, user_id, admin.account_id, had)


@router.post("/{user_id}/invite", status_code=204, summary="Send the invite again")
def resend_invite(user_id: str, request: Request, conn: Db, admin: Admin) -> None:
    row = accounts.get_user(conn, user_id)
    if row is None or row["account_id"] != admin.account_id:
        raise not_found("User", user_id)
    if row["status"] != "invited":
        raise ProblemError(409, "not-invited", "They've already accepted their invite", None)
    problem = send_invite(request, conn, row, admin.name or admin.email)
    if problem:
        raise ProblemError(502, "email-failed", "The invite email couldn't be sent", problem)


@router.put("/{user_id}/apps/{slug}", summary="Let a user open an app, with a role")
def set_grant(user_id: str, slug: str, body: GrantRole, conn: Db, admin: Admin) -> dict[str, Any]:
    with transaction(conn):
        row = accounts.get_user(conn, user_id)
        if row is None or row["account_id"] != admin.account_id:
            raise not_found("User", user_id)
        if row["role"] in ("owner", "admin") and row["id"] != admin.user_id and admin.role != "owner":
            raise ProblemError(403, "forbidden", "Only the account owner can change an admin's apps", None)
        app = _app(conn, admin.account_id, slug)
        try:
            apps.set_grant(conn, user_id, app, body.role)
        except ValueError as exc:
            raise ProblemError(422, "unknown-role", "That role doesn't exist", str(exc)) from exc
        jobs.user_changed(conn, user_id, admin.account_id, [app["id"]])
    return _user_body(conn, row)


@router.delete("/{user_id}/apps/{slug}", status_code=204, summary="Take away access to an app")
def remove_grant(user_id: str, slug: str, conn: Db, admin: Admin) -> None:
    with transaction(conn):
        row = accounts.get_user(conn, user_id)
        if row is None or row["account_id"] != admin.account_id:
            raise not_found("User", user_id)
        if row["role"] in ("owner", "admin") and row["id"] != admin.user_id and admin.role != "owner":
            raise ProblemError(403, "forbidden", "Only the account owner can change an admin's apps", None)
        app_id = _app(conn, admin.account_id, slug)["id"]
        apps.remove_grant(conn, user_id, app_id)
        jobs.user_changed(conn, user_id, admin.account_id, [app_id])


# ---------------------------------------------------------------------------
# Assisted recovery

recovery_router = APIRouter(prefix="/recovery-requests", tags=["Users"])


@recovery_router.get("", summary="People waiting for help getting back in")
def list_recovery(conn: Db, admin: Admin) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT q.id, q.requested_at, u.id AS user_id, u.email, u.name FROM recovery_requests q"
        " JOIN users u ON u.id = q.user_id"
        " WHERE u.account_id = ? AND q.status = 'pending' ORDER BY q.requested_at",
        (admin.account_id,),
    ).fetchall()
    return {"data": [dict(r) for r in rows]}


def _pending(conn: sqlite3.Connection, admin: accounts.Session, request_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute(
        "SELECT q.*, r.role FROM recovery_requests q JOIN users u ON u.id = q.user_id"
        " JOIN account_roles r ON r.user_id = u.id"
        " WHERE q.id = ? AND u.account_id = ? AND q.status = 'pending'",
        (request_id, admin.account_id),
    ).fetchone()
    if row is None:
        raise not_found("Recovery request", request_id)
    if (
        row["user_id"] == admin.user_id
        or row["role"] == "owner"
        or (row["role"] == "admin" and admin.role != "owner")
    ):
        raise ProblemError(403, "forbidden", "Someone else needs to approve this one", None)
    return row


@recovery_router.post("/{request_id}/approve", summary="Approve: get a reset link to hand over")
def approve_recovery(request_id: str, request: Request, conn: Db, admin: Admin) -> dict[str, Any]:
    """The link is shown to the admin, not emailed: the person has lost their email.
    Hand it over in person or by phone. It works once, within 24 hours."""
    settings: Settings = request.app.state.settings
    with transaction(conn):
        row = _pending(conn, admin, request_id)
        conn.execute(
            "UPDATE recovery_requests SET status = 'approved', decided_by = ?, decided_at = ? WHERE id = ?",
            (admin.user_id, links.now(), request_id),
        )
        token = links.create(conn, row["user_id"], "reset", links.ASSISTED_RESET)
        account = conn.execute("SELECT * FROM accounts WHERE id = ?", (admin.account_id,)).fetchone()
    return {"link": f"{account_url(settings, account)}/reset/{token}"}


@recovery_router.post("/{request_id}/decline", status_code=204, summary="Decline a recovery request")
def decline_recovery(request_id: str, conn: Db, admin: Admin) -> None:
    with transaction(conn):
        _pending(conn, admin, request_id)
        conn.execute(
            "UPDATE recovery_requests SET status = 'declined', decided_by = ?, decided_at = ? WHERE id = ?",
            (admin.user_id, links.now(), request_id),
        )


def new_recovery_request(conn: sqlite3.Connection, user_id: str) -> None:
    """At most one pending request per person."""
    if conn.execute(
        "SELECT 1 FROM recovery_requests WHERE user_id = ? AND status = 'pending'", (user_id,)
    ).fetchone():
        return
    conn.execute(
        "INSERT INTO recovery_requests (id, user_id, requested_at) VALUES (?, ?, ?)",
        (new_id("recovery"), user_id, links.now()),
    )
