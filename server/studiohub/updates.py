"""How StudioHub and each app take new versions (design §9, Settings > Updates). Self-hosted only.

Each of them either updates automatically or says when there's a new version (the default), and
can always be updated by hand on the Apps screen. Automatic updates happen inside an update window,
such as 1 am to 5 am where the owner is, or at any time. An update that failed isn't tried again
on its own: the runner keeps the old version running, and the owner can try it by hand.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import runner
from .config import Settings
from .db import transaction

log = logging.getLogger("studiohub")

MODES = ("notify", "auto")


def _state(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM server_state WHERE key = ?", (key,)).fetchone()
    return str(row["value"]) if row else default


def _set(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO server_state (key, value) VALUES (?, ?)"
        " ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def app_mode(conn: sqlite3.Connection, slug: str) -> str:
    value = _state(conn, f"app_updates:{slug}", "notify")
    return value if value in MODES else "notify"


def set_app_mode(conn: sqlite3.Connection, slug: str, mode: str) -> None:
    if mode not in MODES:
        raise ValueError(f"Updates can be {' or '.join(MODES)}")
    _set(conn, f"app_updates:{slug}", mode)


def window(conn: sqlite3.Connection) -> dict[str, Any]:
    """{"any": True} or {"any": False, "start": 1, "end": 5, "zone": "Australia/Perth"}: whole
    hours, where the end hour isn't included, and may be past midnight (22 to 4)."""
    value = _state(conn, "update_window", "any")
    try:
        hours, _, zone = value.partition(" ")
        start, end = (int(h) for h in hours.split("-"))
        return {"any": False, "start": start, "end": end, "zone": zone or "UTC"}
    except ValueError:
        return {"any": True}


def set_window(conn: sqlite3.Connection, start: int | None, end: int | None, zone: str = "UTC") -> None:
    if start is None or end is None:
        _set(conn, "update_window", "any")
        return
    if not (0 <= start < 24 and 0 <= end < 24) or start == end:
        raise ValueError("The window is from one hour of the day to a different one")
    _zone(zone)
    _set(conn, "update_window", f"{start}-{end} {zone}")


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"{name!r} isn't a time zone") from exc


def in_window(conn: sqlite3.Connection, at: datetime | None = None) -> bool:
    chosen = window(conn)
    if chosen["any"]:
        return True
    try:
        zone = _zone(str(chosen["zone"]))
    except ValueError:
        zone = ZoneInfo("UTC")
    hour = (at or datetime.now(UTC)).astimezone(zone).hour
    start, end = int(chosen["start"]), int(chosen["end"])
    return start <= hour < end if start < end else hour >= start or hour < end


def view(settings: Settings, conn: sqlite3.Connection) -> dict[str, Any]:
    offered = {str(e.get("slug")): e for e in runner.catalog(settings)}
    rows = conn.execute(
        "SELECT slug, name, version, image FROM apps WHERE status = 'installed' AND container != ''"
        " ORDER BY name"
    ).fetchall()
    apps = []
    for row in rows:
        entry = offered.get(row["slug"])
        apps.append(
            {
                "slug": row["slug"],
                "name": row["name"],
                "version": row["version"],
                "latest": str(entry.get("version", "")) or None if entry else None,
                "update_available": bool(entry and entry.get("image") and entry["image"] != row["image"]),
                "updates": app_mode(conn, row["slug"]),
            }
        )
    return {"hub": runner.hub_updates(conn), "apps": apps, "window": window(conn)}


def _failed_before(conn: sqlite3.Connection, slug: str, image: str) -> bool:
    return bool(
        conn.execute(
            "SELECT 1 FROM installs WHERE type = 'update_app' AND slug = ? AND image = ?"
            " AND status = 'failed'",
            (slug, image),
        ).fetchone()
    )


def auto_update_apps(settings: Settings, conn: sqlite3.Connection, at: datetime | None = None) -> list[str]:
    """Queue updates for the apps that update automatically, inside the window. Returns their slugs."""
    if settings.hosted or not in_window(conn, at):
        return []
    queued = []
    offered = {str(e.get("slug")): e for e in runner.catalog(settings)}
    with transaction(conn):
        for row in conn.execute(
            "SELECT slug, image FROM apps WHERE status = 'installed' AND container != '' ORDER BY slug"
        ).fetchall():
            entry = offered.get(row["slug"])
            image = str(entry.get("image", "")) if entry else ""
            if not image or image == row["image"] or app_mode(conn, row["slug"]) != "auto":
                continue
            busy = conn.execute(
                "SELECT 1 FROM installs WHERE slug = ? AND status IN ('pending', 'running')", (row["slug"],)
            ).fetchone()
            if busy or _failed_before(conn, row["slug"], image):
                continue
            runner.request(conn, "update_app", row["slug"], image, None)
            queued.append(row["slug"])
    if queued:
        log.info("Updating automatically: %s", ", ".join(queued))
    return queued
