"""/_hub/server/health, /_hub/server/apps/{slug}/logs and /_hub/server/backups: is everything
running, what an app has been saying, and the server's own backups (design §8)."""

from __future__ import annotations

import os
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request, Response

from .. import audit, backups, health
from ..config import Settings
from ..deps import Admin, Db, Owner
from ..docker import EngineDocker
from ..errors import ProblemError

router = APIRouter(prefix="/server", tags=["Health"])


@router.get("/health", summary="Each app: running or not, version, uptime, last error")
def apps_health(request: Request, conn: Db, admin: Admin) -> dict[str, Any]:
    """Owners and admins. On hosted Studio Apps the container details are left out."""
    settings: Settings = request.app.state.settings
    rows = conn.execute(
        "SELECT a.* FROM apps a WHERE a.status = 'installed'"
        + ("" if not settings.hosted else
           " AND a.id IN (SELECT app_id FROM account_apps WHERE account_id = ?)")
        + " ORDER BY a.name",
        () if not settings.hosted else (admin.account_id,),
    ).fetchall()  # fmt: skip
    return {"data": [health.view(conn, r, hosted=settings.hosted) for r in rows], "logs": not settings.hosted}


def _inspector(request: Request) -> Any:
    found = getattr(request.app.state, "inspector", None)
    if found is not None:
        return found
    settings: Settings = request.app.state.settings
    if not os.path.exists(settings.docker_socket):
        raise ProblemError(409, "no-docker", "Logs aren't available here", "StudioHub can't reach Docker.")
    return EngineDocker(settings.docker_socket)


@router.get("/apps/{slug}/logs", summary="An app's last lines of output, with secrets hidden")
def app_logs(
    slug: str,
    request: Request,
    conn: Db,
    owner: Owner,
    lines: Annotated[int, Query(ge=10, le=500)] = 500,
    download: bool = False,
) -> Any:
    """Owners on a self-hosted server only. Read-only: nothing is ever run in the container."""
    settings: Settings = request.app.state.settings
    if settings.hosted:
        raise ProblemError(404, "not-found", "Not found", None)
    app = conn.execute("SELECT * FROM apps WHERE slug = ? AND status = 'installed'", (slug,)).fetchone()
    if app is None or not app["container"]:
        raise ProblemError(404, "not-found", "No such app here", None)
    try:
        text = health.mask(_inspector(request).logs(app["container"], lines))
    except ProblemError:
        raise
    except Exception as exc:
        raise ProblemError(502, "logs-failed", "Couldn't read its log", str(exc)[:300]) from exc
    audit.note(conn, request, owner, "apps", "app.logs", f"Read {app['name']}'s log", target_type="app",
               target_id=slug)  # fmt: skip
    if download:
        return Response(
            text,
            media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{slug}-log.txt"'},
        )
    return {"app": slug, "lines": text.splitlines()}


@router.get("/backups", summary="The server's own backups (_apps and _hub)")
def server_backups(request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    if settings.hosted:
        raise ProblemError(404, "not-found", "Not found", None)
    rows = conn.execute("SELECT * FROM server_backups ORDER BY created_at DESC LIMIT 30").fetchall()
    return {"data": [dict(r) for r in rows]}


@router.post("/backups", status_code=201, summary="Back up the server's own folders now")
def back_up_server(request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    if settings.hosted:
        raise ProblemError(404, "not-found", "Not found", None)
    made = backups.server_backup(settings, conn, "manual")
    audit.note(conn, request, owner, "backups", "server.backup", "Backed up the server's own folders")
    return made
