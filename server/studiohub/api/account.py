"""/_hub/account/owner, /_hub/support and /_hub/status: handing over the account,
letting Studio Apps support in, and the operator's health check."""

from __future__ import annotations

import hmac
from typing import Annotated, Any

from fastapi import APIRouter, Header, Request
from pydantic import Field

from .. import __version__, accounts, audit, jobs
from ..config import Settings
from ..db import now, transaction
from ..deps import Db, Owner
from ..errors import ProblemError
from ..schemas import Strict
from ..security import SafeMailer
from .users import send_invite

router = APIRouter(tags=["Account"])


class HandOver(Strict):
    user_id: Annotated[str, Field(min_length=1, max_length=60)]
    password: Annotated[str, Field(min_length=1, max_length=200)]


@router.post("/account/owner", summary="Make someone else the owner")
def hand_over(body: HandOver, request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    """Owner only, with their password. The new owner must be an active admin; the old owner
    becomes an admin."""
    row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (owner.user_id,)).fetchone()
    if not accounts.check_password(body.password, row["password_hash"]):
        raise ProblemError(422, "bad-password", "That password is wrong", None)
    target = accounts.get_user(conn, body.user_id)
    if target is None or target["account_id"] != owner.account_id or target["id"] == owner.user_id:
        raise ProblemError(404, "not-found", "No such person here", None)
    if target["role"] != "admin" or target["status"] != "active":
        raise ProblemError(
            409, "not-an-admin", "Make them an admin first", "Only an active admin can become the owner."
        )
    with transaction(conn):
        conn.execute("UPDATE account_roles SET role = 'owner' WHERE user_id = ?", (target["id"],))
        conn.execute("UPDATE account_roles SET role = 'admin' WHERE user_id = ?", (owner.user_id,))
        audit.note(
            conn,
            request,
            owner,
            "account",
            "account.owner_changed",
            f"Made {target['name'] or target['email']} the owner, becoming an admin",
            target_type="user",
            target_id=target["id"],
            in_transaction=True,
        )
    return {"owner": target["id"]}


def _support(conn: Db, settings: Settings, account_id: str) -> Any:
    if not settings.support_email:
        raise ProblemError(404, "not-found", "Support access isn't offered here", None)
    return conn.execute(
        "SELECT u.*, r.role FROM users u JOIN account_roles r ON r.user_id = u.id"
        " WHERE u.account_id = ? AND u.email = ?",
        (account_id, settings.support_email),
    ).fetchone()


@router.get("/support", summary="Is Studio Apps support let in?")
def support_status(request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    row = _support(conn, settings, owner.account_id)
    return {
        "email": settings.support_email,
        "enabled": row is not None,
        "status": row["status"] if row else None,
    }


@router.post("/support", summary="Let Studio Apps support in, as an admin")
def enable_support(request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    """Support is invited like anyone else; removing them ends their access at once.
    No server access is involved: support sees exactly what an admin sees."""
    settings: Settings = request.app.state.settings
    if _support(conn, settings, owner.account_id) is None:
        with transaction(conn):
            user_id = accounts.create_user(
                conn, account_id=owner.account_id, email=settings.support_email, name="Studio Apps support",
                role="admin", password=None,
            )  # fmt: skip
        user = accounts.get_user(conn, user_id)
        assert user is not None
        send_invite(request, conn, user, owner.name or owner.email)
        audit.note(
            conn,
            request,
            owner,
            "security",
            "support.let_in",
            "Let Studio Apps support in as an admin",
            target_type="user",
            target_id=user_id,
        )
    return support_status(request, conn, owner)


@router.delete("/support", summary="Take support's access away")
def disable_support(request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    row = _support(conn, settings, owner.account_id)
    if row is not None:
        with transaction(conn):
            had = [
                r["app_id"] for r in conn.execute("SELECT app_id FROM grants WHERE user_id = ?", (row["id"],))
            ]
            conn.execute("DELETE FROM users WHERE id = ?", (row["id"],))
            jobs.user_changed(conn, row["id"], owner.account_id, had)
            audit.note(
                conn,
                request,
                owner,
                "security",
                "support.removed",
                "Took Studio Apps support's access away",
                target_type="user",
                target_id=row["id"],
                in_transaction=True,
            )
    return support_status(request, conn, owner)


@router.get("/status", summary="For uptime monitoring: is everything keeping up?")
def status(
    request: Request, conn: Db, authorization: Annotated[str | None, Header()] = None
) -> dict[str, Any]:
    """Needs `Authorization: Bearer <STUDIOHUB_STATUS_TOKEN>`. `ok` is false when apps are
    failing to take changes, emails are failing, or an account hasn't been backed up for two days."""
    settings: Settings = request.app.state.settings
    given = (authorization or "").removeprefix("Bearer ").strip()
    if not settings.status_token or not hmac.compare_digest(given, settings.status_token):
        raise ProblemError(401, "unauthorized", "Status needs its token", None)
    job_counts = {
        r["status"]: r["n"]
        for r in conn.execute("SELECT status, COUNT(*) AS n FROM jobs WHERE status != 'done' GROUP BY status")
    }
    apps_seen = [
        {"slug": r["slug"], "version": r["version"], "last_heard_at": r["seen"]}
        for r in conn.execute(
            "SELECT a.slug, a.version, (SELECT MAX(received_at) FROM events e WHERE e.app_id = a.id) AS seen"
            " FROM apps a WHERE a.status = 'installed' ORDER BY a.slug"
        )
    ]
    stale = conn.execute(
        "SELECT COUNT(*) FROM accounts a WHERE a.status = 'active' AND EXISTS"
        " (SELECT 1 FROM account_apps aa WHERE aa.account_id = a.id) AND NOT EXISTS"
        " (SELECT 1 FROM backups b WHERE b.account_id = a.id"
        " AND b.created_at > strftime('%Y-%m-%dT%H:%M:%fZ', 'now', '-2 days'))"
    ).fetchone()[0]
    mailer: SafeMailer = request.app.state.mailer
    mail = {"sent": mailer.stats.sent, "failed": mailer.stats.failed, "last_error": mailer.stats.last_error,
            "last_failed_at": mailer.stats.last_failed_at}  # fmt: skip
    ok = not job_counts.get("failed") and not stale and not mailer.stats.failed
    return {
        "ok": ok,
        "version": __version__,
        "checked_at": now(),
        "accounts": conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0],
        "jobs": {"waiting": job_counts.get("pending", 0), "failed": job_counts.get("failed", 0)},
        "accounts_without_recent_backup": stale,
        "email": mail,
        "apps": apps_seen,
    }
