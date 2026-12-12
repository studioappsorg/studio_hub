"""/_hub/server/…: installing, updating and removing apps on a self-hosted server, and updating
StudioHub itself (now, or automatically when the catalog offers a newer one).

Owners only, and only self-hosted: on hosted Studio Apps the operator runs these from the
command line. The work itself is done by the runner, one job at a time, with a log.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request
from pydantic import Field

from .. import __version__, audit, runner, updates
from ..config import Settings
from ..db import transaction
from ..deps import Db, Owner
from ..errors import ProblemError
from ..schemas import Strict

router = APIRouter(prefix="/server", tags=["Server"])


def _self_hosted(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    if settings.hosted:
        raise ProblemError(404, "not-found", "Not found", None)
    return settings


@router.post("/catalog/refresh", summary="Check for new apps and versions now")
def refresh_catalog(request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    settings = _self_hosted(request)
    fetch = getattr(request.app.state, "catalog_fetch", None) or runner.fetch_bytes
    try:
        runner.refresh_catalog(settings, fetch)
    except Exception as exc:
        raise ProblemError(502, "catalog-failed", "Couldn't get the list of apps", str(exc)) from exc
    return catalog(request, conn, owner)


@router.get("/catalog", summary="Apps that can be installed here, and what's installed")
def catalog(request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    settings = _self_hosted(request)
    installed = {r["slug"]: r for r in conn.execute("SELECT slug, image, version, status FROM apps")}
    data = []
    for entry in runner.catalog(settings):
        have = installed.get(entry.get("slug", ""))
        data.append(
            {
                "slug": entry.get("slug"),
                "name": entry.get("name"),
                "description": entry.get("description", ""),
                "image": entry.get("image"),
                "version": entry.get("version", ""),
                "installed": bool(have and have["status"] == "installed"),
                "installed_version": have["version"] if have else None,
                "update_available": bool(
                    have and have["status"] == "installed" and have["image"] != entry.get("image")
                ),
            }
        )
    # Installed apps the catalog no longer lists (a renamed or retired app, such as Timekeeper,
    # now Bookings): still shown, so they can be removed.
    listed = {d["slug"] for d in data}
    for row in conn.execute(
        "SELECT slug, name, version FROM apps WHERE status = 'installed' ORDER BY name"
    ).fetchall():
        if row["slug"] not in listed:
            data.append(
                {
                    "slug": row["slug"],
                    "name": row["name"],
                    "description": "No longer in the app catalog, so it gets no more updates."
                    " You can remove it.",
                    "image": None,
                    "version": "",
                    "installed": True,
                    "installed_version": row["version"],
                    "update_available": False,
                    "retired": True,
                }
            )
    return {"data": data, "refreshable": bool(settings.catalog_url)}


@router.get("/installs", summary="Recent installs and updates, with what happened")
def installs(request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    _self_hosted(request)
    rows = conn.execute(
        "SELECT id, type, slug, image, status, log, created_at, finished_at FROM installs"
        " ORDER BY created_at DESC LIMIT 100"
    ).fetchall()
    return {"data": [dict(r) for r in rows]}


class InstallRequest(Strict):
    type: Literal["install_app", "update_app", "remove_app"]
    slug: Annotated[str, Field(min_length=2, max_length=31, pattern=r"^[a-z][a-z0-9-]+$")]


@router.post("/installs", status_code=202, summary="Install, update or remove an app")
def request_install(body: InstallRequest, request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    """The image always comes from the catalog, never from the request."""
    settings = _self_hosted(request)
    image = ""
    if body.type != "remove_app":
        entry = next((e for e in runner.catalog(settings) if e.get("slug") == body.slug), None)
        if entry is None:
            raise ProblemError(404, "not-in-catalog", "That app isn't available here", None)
        image = str(entry["image"])
    with transaction(conn):
        busy = conn.execute(
            "SELECT 1 FROM installs WHERE slug = ? AND status IN ('pending', 'running')", (body.slug,)
        ).fetchone()
        if busy:
            raise ProblemError(409, "busy", "That app is already being changed", "Wait for it to finish.")
        install_id = runner.request(conn, body.type, body.slug, image, owner.user_id)
        words = {"install_app": "Installed", "update_app": "Updated", "remove_app": "Removed"}[body.type]
        audit.note(
            conn,
            request,
            owner,
            "apps",
            f"app.{body.type}",
            f"{words} {body.slug}",
            target_type="app",
            target_id=body.slug,
            details={"image": image},
            in_transaction=True,
        )
    return {"id": install_id, "status": "pending"}


# --------------------------------------------------------------------------- StudioHub itself


@router.get("/hub", summary="This StudioHub's version, the newest one, and how it updates")
def hub(request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    settings = _self_hosted(request)
    return runner.hub_status(settings, conn, __version__)


class HubUpdates(Strict):
    updates: Literal["notify", "auto"]


@router.put("/hub/updates", summary="Update StudioHub automatically, or say when there's a new version")
def hub_updates(body: HubUpdates, request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    settings = _self_hosted(request)
    with transaction(conn):
        runner.set_hub_updates(conn, body.updates)
        audit.note(
            conn,
            request,
            owner,
            "settings",
            "hub.updates",
            "StudioHub now updates itself"
            if body.updates == "auto"
            else "StudioHub now says when there's an update",
            in_transaction=True,
        )
    if body.updates == "auto":
        runner.auto_update_hub(settings, conn, __version__)
    return runner.hub_status(settings, conn, __version__)


@router.post("/hub/update", status_code=202, summary="Update StudioHub to the newest version now")
def update_hub(request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    """The new version always comes from the catalog. StudioHub starts it beside itself and
    switches over once it's healthy, so apps and sign-ins carry on."""
    settings = _self_hosted(request)
    with transaction(conn):
        if runner.hub_update_busy(conn):
            raise ProblemError(409, "busy", "StudioHub is already being updated", "Wait for it to finish.")
        install_id = runner.request_hub_update(settings, conn, __version__, owner.user_id)
        if install_id is not None:
            audit.note(conn, request, owner, "apps", "hub.update", "Updated StudioHub", in_transaction=True)
    if install_id is None:
        raise ProblemError(409, "up-to-date", "StudioHub is up to date", None)
    return {"id": install_id, "status": "pending"}


# --------------------------------------------------------------------------- updates


@router.get("/updates", summary="How StudioHub and each app take new versions")
def get_updates(request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    return updates.view(_self_hosted(request), conn)


class Window(Strict):
    any: bool = True
    start: Annotated[int, Field(ge=0, le=23)] = 1
    end: Annotated[int, Field(ge=0, le=23)] = 5
    zone: Annotated[str, Field(min_length=1, max_length=64)] = "UTC"
    """The owner's time zone, such as Australia/Perth, which the browser knows."""


class UpdateChoices(Strict):
    hub: Literal["notify", "auto"] | None = None
    apps: dict[str, Literal["notify", "auto"]] = Field(default_factory=dict)
    window: Window | None = None


@router.put("/updates", summary="Automatic or notify, for StudioHub and each app, and when")
def put_updates(body: UpdateChoices, request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    settings = _self_hosted(request)
    installed = {
        r["slug"]: r["name"] for r in conn.execute("SELECT slug, name FROM apps WHERE status = 'installed'")
    }
    unknown = sorted(set(body.apps) - set(installed))
    if unknown:
        raise ProblemError(404, "no-such-app", "That app isn't installed here", ", ".join(unknown))
    changes = []
    try:
        with transaction(conn):
            if body.hub and body.hub != runner.hub_updates(conn):
                runner.set_hub_updates(conn, body.hub)
                changes.append(
                    f"StudioHub {'updates itself' if body.hub == 'auto' else 'says when there is an update'}"
                )
            for slug, mode in sorted(body.apps.items()):
                if mode != updates.app_mode(conn, slug):
                    updates.set_app_mode(conn, slug, mode)
                    how = "updates itself" if mode == "auto" else "says when there is an update"
                    changes.append(f"{installed[slug]} {how}")
            if body.window is not None:
                if body.window.any:
                    updates.set_window(conn, None, None)
                    changes.append("Automatic updates at any time")
                else:
                    updates.set_window(conn, body.window.start, body.window.end, body.window.zone)
                    w = body.window
                    changes.append(f"Automatic updates from {w.start}:00 to {w.end}:00 ({w.zone})")
            if changes:
                audit.note(
                    conn,
                    request,
                    owner,
                    "settings",
                    "server.updates",
                    "; ".join(changes),
                    in_transaction=True,
                )
    except ValueError as exc:
        raise ProblemError(422, "bad-updates", "Those update settings don't work", str(exc)) from exc
    runner.auto_update_hub(settings, conn, __version__)
    updates.auto_update_apps(settings, conn)
    return updates.view(settings, conn)
