"""/_hub/users: the account's people, their account role, and which apps they may open.

Owners and admins manage users. Admins manage members; only the owner manages admins.
Nobody changes, suspends or removes themselves or the owner here.
"""

from __future__ import annotations

import sqlite3
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request
from pydantic import BeforeValidator, EmailStr, Field

from .. import (
    accounts,
    apps,
    audit,
    emailbrand,
    imports,
    invite_options,
    jobs,
    links,
    messages,
    teams,
    twostep,
)
from ..config import Settings
from ..db import transaction
from ..deps import Admin, Db
from ..errors import ProblemError, not_found
from ..ids import new_id
from ..schemas import Strict, normalise_email
from ..security import SafeMailer
from ..tenancy import account_url

router = APIRouter(prefix="/users", tags=["Users"])

# "member" was the everyday role's name before 0.3; it still means "user" for one release.
AssignableRole = Annotated[Literal["admin", "user"], BeforeValidator(accounts.account_role)]


class GrantIn(Strict):
    app: Annotated[str, Field(min_length=1, max_length=40)]
    role: Annotated[str, Field(min_length=1, max_length=40)]


class Invite(Strict):
    email: EmailStr
    name: Annotated[str, Field(max_length=200)] = ""
    role: AssignableRole = "user"
    grants: Annotated[list[GrantIn], Field(default_factory=list, max_length=50)]
    teams: Annotated[list[Annotated[str, Field(max_length=40)]], Field(default_factory=list, max_length=50)]
    """Teams to put them in (F8): they get each team's apps."""
    app_options: Annotated[dict[str, dict[str, Any]], Field(default_factory=dict, max_length=20)]
    """{app slug: {field key: value}}: what the box asked for an app that declares invite_options."""


class UserPatch(Strict):
    name: Annotated[str | None, Field(max_length=200)] = None
    email: EmailStr | None = None
    """Owners only. It's what they sign in with."""
    role: AssignableRole | None = None
    status: Literal["active", "suspended"] | None = None


class GrantRole(Strict):
    role: Annotated[str, Field(min_length=1, max_length=40)]


def _user_body(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    body = accounts.public_user(row)
    body["grants"] = apps.grants_for_user(conn, row["id"])
    body["grant_sources"] = {
        k: v for k, v in apps.role_sources(conn, row["id"]).items() if k in body["grants"]
    }
    body["teams"] = teams.of_user(conn, row["id"])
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
        emailbrand.branded(
            conn,
            account["id"],
            messages.invite(
                to=user["email"],
                name=user["name"],
                inviter=inviter,
                account=account["display_name"],
                link=link,
            ),
            account["display_name"],
        )
    )


def _who(row: sqlite3.Row) -> str:
    return str(row["name"] or row["email"])


def change_email(conn: sqlite3.Connection, user: sqlite3.Row, given: str) -> str:
    """Change what someone signs in with. Links sent to the old address stop working.
    Call inside a transaction."""
    email = normalise_email(given)
    if conn.execute(
        "SELECT 1 FROM users WHERE account_id = ? AND email = ? AND id != ?",
        (user["account_id"], email, user["id"]),
    ).fetchone():
        raise ProblemError(409, "email-taken", "Someone here already uses that email", None)
    conn.execute("UPDATE users SET email = ? WHERE id = ?", (email, user["id"]))
    conn.execute("DELETE FROM tokens WHERE user_id = ?", (user["id"],))
    return email


def tell_old_address(request: Request, conn: sqlite3.Connection, user: sqlite3.Row, old: str) -> None:
    account = conn.execute("SELECT display_name FROM accounts WHERE id = ?", (user["account_id"],)).fetchone()
    mailer: SafeMailer = request.app.state.mailer
    email = messages.email_changed(
        to=old, name=user["name"], account=account["display_name"], new=user["email"]
    )
    mailer.deliver(emailbrand.branded(conn, user["account_id"], email, account["display_name"]))


ROLE_WORDS = {"owner": "Owner", "admin": "Admin", "user": "User"}


@router.get("", summary="Everyone in the account")
def list_users(conn: Db, admin: Admin) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT u.*, r.role FROM users u JOIN account_roles r ON r.user_id = u.id"
        " WHERE u.account_id = ? ORDER BY CASE r.role WHEN 'owner' THEN 0 WHEN 'admin' THEN 1 ELSE 2 END,"
        " lower(u.name), u.email",
        (admin.account_id,),
    ).fetchall()
    return {"data": [_user_body(conn, r) for r in rows]}


def _check_app_options(
    request: Request, conn: sqlite3.Connection, admin: Any, body: Invite, user_id: str
) -> dict[str, dict[str, Any]]:
    """{app id: values} each app accepted. A problem: 422 with {"problems": {slug: {key: why}}}."""
    granted = {g.app for g in body.grants}
    accepted: dict[str, dict[str, Any]] = {}
    problems: dict[str, dict[str, str]] = {}
    account = conn.execute("SELECT username FROM accounts WHERE id = ?", (admin.account_id,)).fetchone()
    for slug, values in body.app_options.items():
        if slug not in granted or not values:
            continue
        app = _app(conn, admin.account_id, slug)
        if not invite_options.offered(app):
            continue
        try:
            found = invite_options.check(
                request.app.state.settings,
                conn,
                _transport(request),
                app,
                account["username"],
                user_id,
                values,
            )
        except invite_options.OptionsUnavailable as exc:
            raise ProblemError(
                503, "app-not-answering", f"{app['name']} isn't answering",
                f"It has to check what you chose for it ({exc}). Try again in a minute.",
            ) from None  # fmt: skip
        if found:
            problems[slug] = found
        else:
            accepted[app["id"]] = values
    if problems:
        first = next(iter(next(iter(problems.values())).values()))
        raise ProblemError(422, "app-options", "Check what you chose for the apps", first, problems=problems)
    return accepted


def _transport(request: Request) -> Any:
    from .. import dashboard

    return getattr(request.app.state, "app_transport", None) or dashboard.quick_http


@router.get("/invite-options/{slug}", summary="What else an app asks for when inviting someone")
def app_invite_options(
    slug: str, request: Request, conn: Db, admin: Admin, name: str = "", email: str = ""
) -> dict[str, Any]:
    """Fields for the Add someone box, for an app that declares invite_options; [] for others."""
    app = _app(conn, admin.account_id, slug)
    if not invite_options.offered(app):
        return {"fields": []}
    account = conn.execute("SELECT username FROM accounts WHERE id = ?", (admin.account_id,)).fetchone()
    try:
        found = invite_options.fields(
            request.app.state.settings, conn, _transport(request), app, account["username"], name, email
        )
    except invite_options.OptionsUnavailable as exc:
        return {"fields": [], "problem": f"{app['name']} isn't answering ({exc}). Try again in a minute."}
    return {"fields": found}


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
    # Apps that ask for more (Inbox: the mailbox address) check it first, so nobody's invited to
    # an address that can't be theirs.
    user_id = new_id("user")
    accepted = _check_app_options(request, conn, admin, body, user_id)
    with transaction(conn):
        user_id = accounts.create_user(
            conn, account_id=admin.account_id, email=email, name=body.name, role=body.role, password=None,
            user_id=user_id,
        )  # fmt: skip
        for app_id, values in accepted.items():
            invite_options.keep(conn, user_id, app_id, values)
        for grant in body.grants:
            try:
                apps.set_grant(conn, user_id, _app(conn, admin.account_id, grant.app), grant.role)
            except ValueError as exc:
                raise ProblemError(422, "unknown-role", "That role doesn't exist", str(exc)) from exc
        joined = []
        for team_id in body.teams:
            team = teams.get(conn, admin.account_id, team_id)
            if team is None:
                raise not_found("Team", team_id)
            teams.add_member(conn, team, user_id)
            joined.append(team["name"])
        audit.record(
            conn,
            account_id=admin.account_id,
            actor=audit.actor_for(request, admin),
            kind="people",
            action="user.invited",
            summary=f"Invited {email} as {ROLE_WORDS[body.role]}",
            target_type="user",
            target_id=user_id,
            details={"role": body.role, "apps": {g.app: g.role for g in body.grants}, "teams": joined},
            request=request,
        )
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
def update_user(user_id: str, body: UserPatch, request: Request, conn: Db, admin: Admin) -> dict[str, Any]:
    """Suspending someone ends their sessions at once. A new email address gets the invite again if
    they haven't accepted it; the old address is told."""
    moved: str | None = None
    with transaction(conn):
        row = _target(conn, admin, user_id)
        actor = audit.actor_for(request, admin)

        def note(action: str, summary: str, **details: Any) -> None:
            audit.record(
                conn,
                account_id=admin.account_id,
                actor=actor,
                kind="people",
                action=action,
                summary=summary,
                target_type="user",
                target_id=user_id,
                details=details,
                request=request,
            )

        if body.name is not None and body.name != row["name"]:
            conn.execute("UPDATE users SET name = ? WHERE id = ?", (body.name, user_id))
            note("user.renamed", f"Renamed {_who(row)} to {body.name or row['email']}", before=row["name"])
        if body.email is not None and normalise_email(body.email) != row["email"]:
            if admin.role != "owner":
                raise ProblemError(403, "forbidden", "Only the owner can change email addresses", None)
            moved = row["email"]
            address = change_email(conn, row, body.email)
            note("user.email_changed", f"Changed {_who(row)}'s email to {address}", before=moved)
        if body.role is not None and body.role != row["role"]:
            if body.role == "admin" and admin.role != "owner":
                raise ProblemError(403, "forbidden", "Only the account owner can make admins", None)
            conn.execute("UPDATE account_roles SET role = ? WHERE user_id = ?", (body.role, user_id))
            note("user.role_changed", f"Made {_who(row)} {ROLE_WORDS[body.role]}", before=row["role"])
        if body.status is not None and body.status != row["status"]:
            if row["status"] == "invited":
                raise ProblemError(409, "invited", "They haven't accepted their invite yet", None)
            conn.execute("UPDATE users SET status = ? WHERE id = ?", (body.status, user_id))
            if body.status == "suspended":
                conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
                note("user.suspended", f"Suspended {_who(row)}")
            else:
                note("user.restored", f"Let {_who(row)} sign in again")
        if body.name is not None or body.status is not None or moved is not None:
            jobs.user_changed(conn, user_id, admin.account_id)
    updated = accounts.get_user(conn, user_id)
    assert updated is not None
    if moved is not None:
        tell_old_address(request, conn, updated, moved)
        if updated["status"] == "invited":
            send_invite(request, conn, updated, admin.name or admin.email)
    return _user_body(conn, updated)


@router.delete("/{user_id}", status_code=204, summary="Remove a user")
def remove_user(user_id: str, request: Request, conn: Db, admin: Admin) -> None:
    with transaction(conn):
        row = _target(conn, admin, user_id)
        had = [r["app_id"] for r in conn.execute("SELECT app_id FROM grants WHERE user_id = ?", (user_id,))]
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        audit.record(
            conn,
            account_id=admin.account_id,
            actor=audit.actor_for(request, admin),
            kind="people",
            action="user.removed",
            summary=f"Removed {_who(row)} ({row['email']})",
            target_type="user",
            target_id=user_id,
            request=request,
        )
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
    with transaction(conn):
        audit.record(
            conn,
            account_id=admin.account_id,
            actor=audit.actor_for(request, admin),
            kind="people",
            action="user.invite_resent",
            summary=f"Sent {row['email']}'s invite again",
            target_type="user",
            target_id=user_id,
            request=request,
        )


@router.put("/{user_id}/apps/{slug}", summary="Let a user open an app, with a role")
def set_grant(
    user_id: str, slug: str, body: GrantRole, request: Request, conn: Db, admin: Admin
) -> dict[str, Any]:
    with transaction(conn):
        row = accounts.get_user(conn, user_id)
        if row is None or row["account_id"] != admin.account_id:
            raise not_found("User", user_id)
        if row["role"] in ("owner", "admin") and row["id"] != admin.user_id and admin.role != "owner":
            raise ProblemError(403, "forbidden", "Only the account owner can change an admin's apps", None)
        app = _app(conn, admin.account_id, slug)
        before = apps.grants_for_user(conn, user_id).get(slug)
        try:
            apps.set_grant(conn, user_id, app, body.role)
        except ValueError as exc:
            raise ProblemError(422, "unknown-role", "That role doesn't exist", str(exc)) from exc
        jobs.user_changed(conn, user_id, admin.account_id, [app["id"]])
        if before != body.role:
            role_name = next((r.name for r in apps.manifest_of(app).roles if r.id == body.role), body.role)
            audit.record(
                conn,
                account_id=admin.account_id,
                actor=audit.actor_for(request, admin),
                kind="access",
                action="access.granted" if before is None else "access.role_changed",
                summary=f"{_who(row)} can open {app['name']} as {role_name}",
                target_type="user",
                target_id=user_id,
                details={"app": slug, "role": body.role, "before": before},
                request=request,
            )
    return _user_body(conn, row)


@router.delete("/{user_id}/apps/{slug}", status_code=204, summary="Take away access to an app")
def remove_grant(user_id: str, slug: str, request: Request, conn: Db, admin: Admin) -> None:
    with transaction(conn):
        row = accounts.get_user(conn, user_id)
        if row is None or row["account_id"] != admin.account_id:
            raise not_found("User", user_id)
        if row["role"] in ("owner", "admin") and row["id"] != admin.user_id and admin.role != "owner":
            raise ProblemError(403, "forbidden", "Only the account owner can change an admin's apps", None)
        app = _app(conn, admin.account_id, slug)
        had = slug in apps.grants_for_user(conn, user_id)
        apps.remove_grant(conn, user_id, app["id"])
        jobs.user_changed(conn, user_id, admin.account_id, [app["id"]])
        if had:
            audit.record(
                conn,
                account_id=admin.account_id,
                actor=audit.actor_for(request, admin),
                kind="access",
                action="access.removed",
                summary=f"{_who(row)} can no longer open {app['name']}",
                target_type="user",
                target_id=user_id,
                details={"app": slug},
                request=request,
            )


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
        # They've lost their way in, which may be their phone too: two-step starts again (F9).
        cleared = twostep.clear(conn, row["user_id"])
        account = conn.execute("SELECT * FROM accounts WHERE id = ?", (admin.account_id,)).fetchone()
        person = accounts.get_user(conn, row["user_id"])
        audit.record(
            conn,
            account_id=admin.account_id,
            actor=audit.actor_for(request, admin),
            kind="security",
            action="recovery.approved",
            summary=f"Made a reset link for {_who(person) if person else 'someone'}, who couldn't sign in"
            + (", and cleared their two-step sign-in" if cleared else ""),
            target_type="user",
            target_id=row["user_id"],
            request=request,
        )
    return {"link": f"{account_url(settings, account)}/reset/{token}"}


@recovery_router.post("/{request_id}/decline", status_code=204, summary="Decline a recovery request")
def decline_recovery(request_id: str, request: Request, conn: Db, admin: Admin) -> None:
    with transaction(conn):
        row = _pending(conn, admin, request_id)
        person = accounts.get_user(conn, row["user_id"])
        audit.record(
            conn,
            account_id=admin.account_id,
            actor=audit.actor_for(request, admin),
            kind="security",
            action="recovery.declined",
            summary=f"Declined {_who(person) if person else 'someone'}'s request for help signing in",
            target_type="user",
            target_id=row["user_id"],
            request=request,
        )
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
