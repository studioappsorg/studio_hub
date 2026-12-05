"""/_hub/apps: the apps this account uses, with the roles each offers and how they're keeping up."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from .. import apps, audit, jobs
from ..db import transaction
from ..deps import Admin, Db
from ..errors import ProblemError

router = APIRouter(prefix="/apps", tags=["Apps"])


@router.get("", summary="Apps available in this account")
def list_apps(conn: Db, admin: Admin) -> dict[str, Any]:
    data = []
    for row in apps.account_apps(conn, admin.account_id):
        body = apps.public_app(row)
        counts = {
            r["status"]: r["n"]
            for r in conn.execute(
                "SELECT status, COUNT(*) AS n FROM jobs WHERE app_id = ? AND account_id = ?"
                " AND status IN ('pending', 'failed') GROUP BY status",
                (row["id"], admin.account_id),
            )
        }
        problem = conn.execute(
            "SELECT last_error FROM jobs WHERE app_id = ? AND account_id = ? AND last_error != ''"
            " AND status != 'done' ORDER BY next_attempt_at DESC LIMIT 1",
            (row["id"], admin.account_id),
        ).fetchone()
        seen = conn.execute("SELECT MAX(received_at) FROM events WHERE app_id = ?", (row["id"],)).fetchone()[
            0
        ]
        body["sync"] = {
            "waiting": counts.get("pending", 0),
            "failed": counts.get("failed", 0),
            "last_error": problem["last_error"] if problem else None,
            "last_heard_at": seen,
        }
        data.append(body)
    return {"data": data}


@router.post("/{slug}/resync", status_code=202, summary="Ask an app to fetch everyone again")
def resync(slug: str, request: Request, conn: Db, admin: Admin) -> dict[str, Any]:
    with transaction(conn):
        app = apps.app_by_slug(conn, admin.account_id, slug)
        if app is None:
            raise ProblemError(404, "not-found", "That app isn't available in this account", None)
        jobs.enqueue(conn, "sync", app["id"], admin.account_id)
        audit.note(
            conn,
            request,
            admin,
            "apps",
            "app.resync",
            f"Asked {app['name']} to fetch everyone again",
            target_type="app",
            target_id=slug,
            in_transaction=True,
        )
    return {"status": "queued"}
