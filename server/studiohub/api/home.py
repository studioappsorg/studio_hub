"""/_hub/me/attention and /_hub/me/home: what needs doing, for the left panel on every screen,
and the live Home screen (design §7).

Needs attention has the hub's own items and the apps' (dashboard.py), by level, and (for the
owner) the setup checklist. Each item links to the screen that deals with it, and can be put
aside for a day. Home adds each app's tile with its figures, and recent activity.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Path, Query, Request
from pydantic import Field

from .. import __version__, apps, automations, dashboard, runner
from .. import search as searching
from ..config import Settings
from ..deps import Db, Person
from ..errors import ProblemError
from ..schemas import Strict

router = APIRouter(prefix="/me", tags=["Home"])
log = logging.getLogger(__name__)

Tone = Literal["danger", "warning", "accent"]
INVITE_STALE_DAYS = 7
BACKUP_STALE_DAYS = 2


def _ago(days: float) -> str:
    """A moment `days` ago, in the same form as db.now(), so the two compare as text."""
    moment = datetime.now(UTC) - timedelta(days=days)
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _item(key: str, tone: Tone, title: str, href: str, detail: str = "") -> dict[str, str]:
    return {"key": key, "tone": tone, "title": title, "detail": detail, "href": href}


def _plural(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


def _value(conn: sqlite3.Connection, sql: str, *args: object) -> Any:
    row = conn.execute(sql, args).fetchone()
    return row[0] if row is not None else None


def attention_items(
    settings: Settings, conn: sqlite3.Connection, account_id: str, role: str
) -> list[dict[str, str]]:
    """The hub's own items for this person, most urgent first. Owners and admins only."""
    if role not in ("owner", "admin"):
        return []
    items: list[dict[str, str]] = []

    failed = _value(
        conn, "SELECT COUNT(DISTINCT app_id) FROM jobs WHERE account_id = ? AND status = 'failed'", account_id
    )
    if failed:
        items.append(
            _item(
                "apps-not-taking-changes",
                "danger",
                f"{failed} {_plural(failed, "app isn't", "apps aren't")} taking changes",
                "/apps",
                "Changes to people haven't reached them. They'll catch up when they're back.",
            )
        )

    if not settings.hosted:
        broken = _value(
            conn,
            "SELECT slug FROM installs WHERE status = 'failed'"
            " AND type IN ('install_app', 'update_app', 'update_hub') AND created_at > ? LIMIT 1",
            _ago(1),
        )
        if broken:
            items.append(
                _item(
                    "install-failed",
                    "danger",
                    "An install or update didn't work",
                    "/apps",
                    "Open Apps to see what happened.",
                )
            )

    recovery = _value(
        conn,
        "SELECT COUNT(*) FROM recovery_requests q JOIN users u ON u.id = q.user_id"
        " WHERE u.account_id = ? AND q.status = 'pending'",
        account_id,
    )
    if recovery:
        items.append(
            _item(
                "recovery",
                "warning",
                f"{recovery} {_plural(recovery, 'person needs', 'people need')} help signing in",
                "/people",
                "They can't get into their email.",
            )
        )

    has_apps = _value(conn, "SELECT 1 FROM account_apps WHERE account_id = ? LIMIT 1", account_id)
    if has_apps and settings.backup_every_hours > 0:
        recent = _value(
            conn,
            "SELECT 1 FROM backups WHERE account_id = ? AND created_at > ? LIMIT 1",
            account_id,
            _ago(BACKUP_STALE_DAYS),
        )
        if not recent:
            items.append(
                _item(
                    "no-backup",
                    "warning",
                    f"No backup for {BACKUP_STALE_DAYS} days",
                    "/settings/backups",
                    "Back up now, then check why the daily backup isn't running.",
                )
            )

    stale = _value(
        conn,
        "SELECT COUNT(*) FROM users WHERE account_id = ? AND status = 'invited' AND created_at < ?",
        account_id,
        _ago(INVITE_STALE_DAYS),
    )
    if stale:
        items.append(
            _item(
                "invites",
                "accent",
                f"{stale} {_plural(stale, "invite hasn't", "invites haven't")} been accepted",
                "/people",
                f"Sent over {INVITE_STALE_DAYS} days ago. You can send them again.",
            )
        )

    from .. import appmail, business

    down = conn.execute(
        "SELECT a.name FROM app_health h JOIN apps a ON a.id = h.app_id"
        " JOIN account_apps aa ON aa.app_id = a.id AND aa.account_id = ?"
        " WHERE h.status IN ('not_responding', 'stopped') ORDER BY a.name",
        (account_id,),
    ).fetchall()
    if down:
        names = [r["name"] for r in down]
        items.insert(
            0,
            _item(
                "apps-down",
                "danger",
                f"{names[0]} isn't responding" if len(names) == 1 else f"{len(names)} apps aren't responding",
                "/apps",
                "Open Apps to see what's wrong and read its log.",
            ),
        )

    offers = business.open_offers(conn, account_id)
    if offers:
        first = offers[0]["app"]["name"]
        items.append(
            _item(
                "settings-offers",
                "accent",
                f"{first} has business details to share"
                if len(offers) == 1
                else f"{len(offers)} apps have business details to share",
                "/business/joining",
                "Choose which details to use for every app.",
            )
        )
    bounced = appmail.failures(conn, account_id)
    if bounced:
        items.append(
            _item(
                "mail-failed",
                "danger",
                f"{bounced} {_plural(bounced, "email wasn't", "emails weren't")} sent",
                "/settings/sent",
                "See why in the sent email list, then send them again.",
            )
        )

    if not settings.hosted:
        try:
            if _updates_ready(settings, conn):
                items.append(_item("updates", "accent", "Updates are ready", "/apps"))
        except Exception:  # a broken catalog file mustn't break every screen
            log.exception("Couldn't check for updates")
    return items


def _updates_ready(settings: Settings, conn: sqlite3.Connection) -> bool:
    if runner.hub_status(settings, conn, __version__)["update_available"]:
        return True
    rows = conn.execute("SELECT slug, image FROM apps WHERE status = 'installed'")
    installed = {r["slug"]: r["image"] for r in rows}
    return any(
        e.get("slug") in installed and installed[e["slug"]] and installed[e["slug"]] != e.get("image")
        for e in runner.catalog(settings)
    )


def setup_checklist(settings: Settings, conn: sqlite3.Connection, account_id: str) -> list[dict[str, Any]]:
    """The owner's first steps (design §3.6). Each opens the screen that does it."""
    from .. import business

    profile = business.section(conn, account_id, "profile")
    steps: list[dict[str, Any]] = [
        {
            "key": "business",
            "label": "Fill in your business details",
            "href": "/business",
            "done": bool(profile.business_name),
        },
        {
            "key": "email",
            "label": "Set up email",
            "href": "/settings/email",
            "done": bool(business.section(conn, account_id, "sending").ready)
            if settings.hosted
            else bool(settings.smtp_host),
        },
    ]
    steps.append(
        {
            "key": "first-app",
            "label": "Add your first app",
            "href": "/apps",
            "done": _value(conn, "SELECT 1 FROM account_apps WHERE account_id = ? LIMIT 1", account_id) == 1,
        }
    )
    installed = _value(conn, "SELECT COUNT(*) FROM account_apps WHERE account_id = ?", account_id)
    if installed >= 2:
        steps.append(
            {
                "key": "connect",
                "label": "Connect your apps",
                "href": "/automations/recipes",
                "done": _value(conn, "SELECT 1 FROM automations WHERE account_id = ? LIMIT 1", account_id)
                == 1,
            }
        )
    steps.append(
        {
            "key": "team",
            "label": "Invite your team",
            "href": "/people/new",
            "done": _value(conn, "SELECT COUNT(*) FROM users WHERE account_id = ?", account_id) > 1,
        }
    )
    steps.append(
        {
            "key": "backups",
            "label": "Make your first backup",
            "href": "/settings/backups",
            "done": _value(conn, "SELECT 1 FROM backups WHERE account_id = ? LIMIT 1", account_id) == 1,
        }
    )
    return steps


def _transport(request: Request) -> dashboard.Transport:
    return getattr(request.app.state, "app_transport", None) or dashboard.quick_http


@router.get("/attention", summary="What needs doing, for the left panel")
def attention(request: Request, conn: Db, person: Person) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    checklist = setup_checklist(settings, conn, person.account_id) if person.role == "owner" else []
    from_apps = dashboard.app_attention(
        settings, conn, _transport(request), person.user_id, person.account_id
    )
    return {
        "items": dashboard.merge(
            conn,
            person.user_id,
            attention_items(settings, conn, person.account_id, person.role),
            automations.attention(conn, person.account_id, person.user_id, person.role),
            from_apps,
        ),
        "checklist": checklist if any(not s["done"] for s in checklist) else [],
    }


@router.get("/home", summary="Home in one call: app tiles with figures, needs attention, activity")
def home(request: Request, conn: Db, person: Person) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    return {
        "tiles": dashboard.tiles(settings, conn, _transport(request), person.user_id, person.account_id),
        "attention": attention(request, conn, person),
        "activity": dashboard.activity(conn, person.user_id, person.account_id),
    }


class TileChoice(Strict):
    stats: Annotated[list[Annotated[str, Field(max_length=60)]], Field(max_length=2)]


@router.put("/home/tiles/{slug}", summary="Which figures an app's tile shows (up to two)")
def choose_figures(slug: str, body: TileChoice, conn: Db, person: Person) -> dict[str, Any]:
    role = apps.grants_for_user(conn, person.user_id).get(slug)
    app = apps.app_by_slug(conn, person.account_id, slug)
    if role is None or app is None:
        raise ProblemError(404, "not-found", "You don't have that app", None)
    return {"chosen": dashboard.choose(conn, person.user_id, app, role, body.stats)}


class Dismissal(Strict):
    count: Annotated[int, Field(ge=0, le=1_000_000)] = 0
    """How many there were when it was put aside: more than this brings it back sooner."""


@router.post("/attention/{key}/dismiss", summary="Put a needs-attention item aside for a day")
def dismiss(
    key: Annotated[str, Path(max_length=100)], body: Dismissal, conn: Db, person: Person
) -> dict[str, Any]:
    if automations.dismiss_notice(conn, person.user_id, key):
        return {"key": key, "until": None}  # a notice from an automation goes for good
    return {"key": key, "until": dashboard.dismiss(conn, person.user_id, key, body.count)}


@router.get("/search", summary="Search everywhere: the hub and every app this person can open")
def search(
    request: Request, conn: Db, person: Person, q: Annotated[str, Query(min_length=1, max_length=100)]
) -> dict[str, Any]:
    """Apps answer within 800 ms or are named in `slow`; each filters by the person's role there."""
    settings: Settings = request.app.state.settings
    transport = getattr(request.app.state, "app_transport", None) or dashboard.quick_http
    return searching.everywhere(settings, conn, transport, person, q.strip())
