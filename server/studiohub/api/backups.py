"""/_hub/backups and /_hub/account: backups, restores, exports, and deleting the account."""

from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import Field

from .. import accounts, audit, backups, jobs
from ..config import Settings
from ..db import transaction
from ..deps import Admin, Db, Owner
from ..errors import ProblemError
from ..schemas import Strict

router = APIRouter(tags=["Backups"])


def _account(conn: Db, account_id: str) -> Any:
    return conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()


@router.get("/backups", summary="This account's backups, newest first")
def list_backups(conn: Db, admin: Admin) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT id, kind, bytes, offsite, created_at FROM backups WHERE account_id = ?"
        " ORDER BY created_at DESC",
        (admin.account_id,),
    ).fetchall()
    return {"data": [dict(r) for r in rows]}


@router.post("/backups", status_code=201, summary="Back up now")
def back_up_now(request: Request, conn: Db, admin: Admin) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    made = backups.backup(settings, conn, _account(conn, admin.account_id), "manual")
    audit.note(
        conn,
        request,
        admin,
        "backups",
        "backup.made",
        "Backed up now",
        target_type="backup",
        target_id=str(made.get("id", "")),
    )
    return made


class Confirm(Strict):
    confirm: bool


@router.post("/backups/{backup_id}/restore", summary="Put this account's data back as it was")
def restore(backup_id: str, body: Confirm, request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    """Owner only. Everything since the backup is replaced, though a backup of how things
    are now is made first, so this can be undone."""
    if not body.confirm:
        raise ProblemError(422, "not-confirmed", "Confirm the restore", None)
    settings: Settings = request.app.state.settings
    try:
        backups.restore(settings, conn, _account(conn, owner.account_id), backup_id)
    except LookupError as exc:
        raise ProblemError(404, "not-found", "No such backup", None) from exc
    audit.note(
        conn,
        request,
        owner,
        "backups",
        "backup.restored",
        "Restored the account from a backup",
        target_type="backup",
        target_id=backup_id,
    )
    return {"status": "restored"}


@router.get("/account/export", summary="Download everything in this account")
def export(request: Request, conn: Db, owner: Owner) -> StreamingResponse:
    """Owner only. A zip of every app's data plus the account's people, roles and app access."""
    settings: Settings = request.app.state.settings
    account = _account(conn, owner.account_id)
    data = backups.export(settings, conn, account)
    audit.note(conn, request, owner, "account", "account.exported", "Downloaded everything in the account")
    stamp = datetime.now(UTC).strftime("%Y-%m-%d")
    return StreamingResponse(
        io.BytesIO(data),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{account["username"]}-{stamp}.zip"'},
    )


class DeleteAccount(Strict):
    password: Annotated[str, Field(min_length=1, max_length=200)]


@router.post("/account/delete", summary="Delete this account (after a grace period)")
def delete_account(body: DeleteAccount, request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    """Owner only, with their password. Apps stop working for the account at once; the
    data is deleted for good when the grace period ends, unless the owner changes their mind."""
    settings: Settings = request.app.state.settings
    row = conn.execute("SELECT email, password_hash FROM users WHERE id = ?", (owner.user_id,)).fetchone()
    if not accounts.check_password(body.password, row["password_hash"]):
        raise ProblemError(422, "bad-password", "That password is wrong", None)
    when = (datetime.now(UTC) + timedelta(days=settings.delete_grace_days)).isoformat(timespec="milliseconds")
    when = when.replace("+00:00", "Z")
    with transaction(conn):
        conn.execute("UPDATE accounts SET delete_after = ? WHERE id = ?", (when, owner.account_id))
        audit.note(
            conn,
            request,
            owner,
            "account",
            "account.delete_requested",
            f"Asked for the account to be deleted after {when[:10]}",
            in_transaction=True,
        )
        for app_id in jobs.app_ids_for_account(conn, owner.account_id):
            jobs.enqueue(conn, "deprovision", app_id, owner.account_id)
    return {"delete_after": when}


@router.post("/account/keep", summary="Don't delete this account after all")
def keep_account(request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    with transaction(conn):
        conn.execute("UPDATE accounts SET delete_after = NULL WHERE id = ?", (owner.account_id,))
        audit.note(
            conn, request, owner, "account", "account.kept", "Kept the account after all", in_transaction=True
        )
        for app_id in jobs.app_ids_for_account(conn, owner.account_id):
            jobs.enqueue(conn, "provision", app_id, owner.account_id)
    return {"delete_after": None}
