"""App health (design §8.1): is each app running, and if not, since when.

Every minute the job runner asks each installed app for `GET /_studio/health` and, on a server
the hub manages, Docker for the container's state, restarts and memory. Three failures in a row
make the app "Not responding" (an item in Needs attention). After 15 minutes down, the owners
of the accounts that use it get one email; when it's back, another.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any

from .db import transaction
from .mailer import Email, Mailer

log = logging.getLogger("studiohub")

DOWN_AFTER = 3
EMAIL_AFTER = timedelta(minutes=15)
KEEP_DAYS = 30
NAMES = {
    "running": "Running",
    "not_responding": "Not responding",
    "updating": "Updating",
    "stopped": "Stopped",
    "unknown": "Checking",
}


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _owners_of(conn: sqlite3.Connection, app_id: str) -> list[str]:
    rows = conn.execute(
        "SELECT DISTINCT u.email FROM users u JOIN account_roles r ON r.user_id = u.id"
        " JOIN account_apps aa ON aa.account_id = u.account_id"
        " WHERE aa.app_id = ? AND r.role = 'owner' AND u.status = 'active'",
        (app_id,),
    ).fetchall()
    return [r["email"] for r in rows]


def check_app(
    conn: sqlite3.Connection,
    app: sqlite3.Row,
    *,
    call: Any,
    inspector: Any = None,
    mailer: Mailer | None = None,
    base_url: str = "",
    moment: datetime | None = None,
) -> str:
    """Check one app and record what was found. Returns its status."""
    at = moment or datetime.now(UTC)
    busy = conn.execute(
        "SELECT 1 FROM installs WHERE slug = ? AND status IN ('pending', 'running')", (app["slug"],)
    ).fetchone()
    container: dict[str, Any] = {}
    if inspector is not None and app["container"]:
        try:
            container = inspector.inspect(app["container"]) or {"state": "missing"}
        except Exception as exc:
            container = {"state": "unknown", "error": str(exc)[:200]}
    checks: list[Any] = []
    error = ""
    try:
        answer = call(app, "GET", "/_studio/health") or {}
        if not isinstance(answer, dict) or answer.get("status") != "ok":
            error = f"It said it isn't well: {str(answer)[:200]}"
        checks = list(answer.get("checks") or []) if isinstance(answer, dict) else []
    except Exception as exc:
        error = str(exc)[:300] or type(exc).__name__
    if container.get("state") in ("exited", "dead", "missing") and not error:
        error = f"Its container is {container['state']}"

    old = conn.execute("SELECT * FROM app_health WHERE app_id = ?", (app["id"],)).fetchone()
    failures = 0 if not error else (old["failures_in_row"] if old else 0) + 1
    if busy:
        status = "updating"
    elif not error:
        status = "running"
    elif failures >= DOWN_AFTER:
        status = "stopped" if container.get("state") in ("exited", "dead") else "not_responding"
    else:
        status = old["status"] if old else "unknown"  # not down until it's missed three in a row
    down_since = (old["down_since"] if old and old["down_since"] else _iso(at)) if error else None
    emailed_at = old["emailed_at"] if old and error else None

    to_send: list[Email] = []
    if error and not busy and not emailed_at and down_since and at - _parse(down_since) >= EMAIL_AFTER:
        emailed_at = _iso(at)
        since = down_since[:16].replace("T", " ")
        to_send = [
            Email(to, f"{app['name']} isn't responding",
                  f"{app['name']} hasn't answered StudioHub since {since} UTC.\n\n"
                  f"What StudioHub saw: {error}\n\n"
                  f"Open Apps in StudioHub to see its log: {base_url}/apps\n")
            for to in _owners_of(conn, app["id"])
        ]  # fmt: skip
    elif not error and old and old["emailed_at"]:
        to_send = [
            Email(to, f"{app['name']} is back", f"{app['name']} is answering StudioHub again.\n")
            for to in _owners_of(conn, app["id"])
        ]

    day = at.strftime("%Y-%m-%d")
    with transaction(conn):
        conn.execute(
            "INSERT INTO app_health (app_id, status, checks, container, last_error, checked_at,"
            " failures_in_row, down_since, emailed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (app_id) DO UPDATE SET status = excluded.status, checks = excluded.checks,"
            " container = excluded.container, last_error = CASE WHEN excluded.last_error = ''"
            " THEN app_health.last_error ELSE excluded.last_error END, checked_at = excluded.checked_at,"
            " failures_in_row = excluded.failures_in_row, down_since = excluded.down_since,"
            " emailed_at = excluded.emailed_at",
            (app["id"], status, json.dumps(checks)[:4000], json.dumps(container), error, _iso(at),
             failures, down_since, emailed_at),
        )  # fmt: skip
        if not busy:
            conn.execute(
                "INSERT INTO app_uptime (app_id, day, checks, ok) VALUES (?, ?, 1, ?)"
                " ON CONFLICT (app_id, day) DO UPDATE SET checks = checks + 1, ok = ok + excluded.ok",
                (app["id"], day, 0 if error else 1),
            )
    for email in to_send:
        if mailer is not None:
            try:
                mailer.send(email)
            except Exception:
                log.exception("Couldn't email %s about %s", email.to, app["slug"])
    return status


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def check_all(conn: sqlite3.Connection, **kwargs: Any) -> int:
    rows = conn.execute("SELECT * FROM apps WHERE status = 'installed' AND upstream != ''").fetchall()
    for app in rows:
        try:
            check_app(conn, app, **kwargs)
        except Exception:
            log.exception("Health check of %s failed", app["slug"])
    cutoff = (kwargs.get("moment") or datetime.now(UTC)) - timedelta(days=KEEP_DAYS)
    with transaction(conn):
        conn.execute("DELETE FROM app_uptime WHERE day < ?", (cutoff.strftime("%Y-%m-%d"),))
    return len(rows)


def uptime(conn: sqlite3.Connection, app_id: str, moment: datetime | None = None) -> float | None:
    """Share of checks answered over the last 7 days, or None before the first check."""
    since = ((moment or datetime.now(UTC)) - timedelta(days=6)).strftime("%Y-%m-%d")
    row = conn.execute(
        "SELECT SUM(checks) AS checks, SUM(ok) AS ok FROM app_uptime WHERE app_id = ? AND day >= ?",
        (app_id, since),
    ).fetchone()
    return round(100 * row["ok"] / row["checks"], 1) if row and row["checks"] else None


def view(conn: sqlite3.Connection, app: sqlite3.Row, *, hosted: bool) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM app_health WHERE app_id = ?", (app["id"],)).fetchone()
    status = row["status"] if row else "unknown"
    problems = [
        {"account": r["username"], "type": r["type"], "at": r["received_at"]}
        for r in conn.execute(
            "SELECT a.username, e.type, MAX(e.received_at) AS received_at FROM events e"
            " JOIN accounts a ON a.id = e.account_id WHERE e.app_id = ? AND e.type LIKE '%failed'"
            " AND e.received_at > strftime('%Y-%m-%dT%H:%M:%fZ', 'now', '-7 days')"
            " GROUP BY a.username, e.type ORDER BY received_at DESC",
            (app["id"],),
        )
    ]
    return {
        "slug": app["slug"],
        "name": app["name"],
        "version": app["version"],
        "status": status,
        "status_name": NAMES[status],
        "checked_at": row["checked_at"] if row else None,
        "down_since": row["down_since"] if row else None,
        "last_error": row["last_error"] if row else "",
        "checks": json.loads(row["checks"]) if row else [],
        "container": {} if hosted or not row else json.loads(row["container"]),
        "uptime_7_days": uptime(conn, app["id"]),
        "has_logs": not hosted and bool(app["container"]),
        "problems": problems,
    }


# --------------------------------------------------------------------------- logs

_SECRETS = [
    re.compile(r"(?i)\b(bearer)(\s+)()([A-Za-z0-9._~+/=-]{8,})"),
    re.compile(r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|credential|authorization)"
               r"(\s*[=:]\s*|\"\s*:\s*\")(\"?)([^\s\"',;&]+)"),
    re.compile(r"()()()\b(shc_[A-Za-z0-9_-]{10,}|sk_(live|test)_[A-Za-z0-9]{8,}|AKIA[0-9A-Z]{16})"),
    re.compile(r"(?i)(://[^:/\s]+:)()()([^@\s]+)(?=@)"),
]  # fmt: skip


def mask(text: str) -> str:
    """Hide passwords, keys and tokens in log lines before anyone sees them (design §8.2)."""
    for pattern in _SECRETS:
        text = pattern.sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}••••••", text)
    return text
