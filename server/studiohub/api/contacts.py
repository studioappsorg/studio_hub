"""/_hub/contacts/bring-in: the owner's one-time "Bring in existing contacts" (F10, design §12.1).
The work is in contactsync.py."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, BackgroundTasks, Request

from .. import audit, contactsync, dashboard
from ..db import transaction
from ..deps import Admin, Db, Owner
from ..errors import ProblemError

router = APIRouter(prefix="/contacts", tags=["Contacts"])


@router.get("/bring-in", summary="Whether it can run, which apps take part, and the latest run")
def status(conn: Db, admin: Admin) -> dict[str, Any]:
    latest = conn.execute(
        "SELECT * FROM contact_imports WHERE account_id = ? ORDER BY started_at DESC LIMIT 1",
        (admin.account_id,),
    ).fetchone()
    has_contact = conn.execute(
        "SELECT 1 FROM apps a JOIN account_apps aa ON aa.app_id = a.id WHERE aa.account_id = ? AND a.slug = ?"
        " AND a.status = 'installed'",
        (admin.account_id, contactsync.CONTACT),
    ).fetchone()
    return {
        "contact_installed": bool(has_contact),
        "apps": [
            {"slug": r["slug"], "name": r["name"]}
            for r in contactsync.apps_with_people(conn, admin.account_id)
        ],
        "latest": contactsync.public(latest) if latest else None,
    }


@router.post("/bring-in", status_code=202, summary="Bring everyone in your apps into Contact")
def bring_in(request: Request, background: BackgroundTasks, conn: Db, owner: Owner) -> dict[str, Any]:
    try:
        with transaction(conn):
            run_id = contactsync.start(conn, owner.account_id, owner.user_id)
            audit.note(conn, request, owner, "people", "contacts.bring_in",
                       "Started bringing everyone in the apps into Contact", in_transaction=True)  # fmt: skip
    except contactsync.NotPossible as exc:
        raise ProblemError(422, "contacts", str(exc), None) from exc
    transport = getattr(request.app.state, "app_transport", None) or dashboard.quick_http
    background.add_task(contactsync.run, request.app.state.settings, transport, run_id)
    row = conn.execute("SELECT * FROM contact_imports WHERE id = ?", (run_id,)).fetchone()
    return contactsync.public(row)
