"""The live Home screen (design §7): app figures, needs attention from apps, recent activity.

The hub asks apps on the internal network, signed like every other hub call. For attention it
adds the person's hub ID and their role in that app (`user`, `role`), and the app answers only
with what that person could open themselves. Apps are asked in parallel with a short limit, so
a slow or broken app leaves its tile without figures and its items out, never a broken Home.

Contract 2 replies:
  GET /_studio/accounts/{a}/stats             {"stats": {"<id>": {"value": 1250.5, "text": "$1,250.50"}}}
                                              (a bare number is fine too)
  GET /_studio/accounts/{a}/attention?user=   {"items": [{"key", "text", "count", "link", "level"}]}
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import urllib.error
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any
from urllib.parse import quote

from . import apps, jws
from .config import Settings
from .db import now, transaction
from .keys import ensure_signing_key

log = logging.getLogger("studiohub")

Transport = Callable[[str, str, dict[str, str], bytes | None], tuple[int, bytes]]

STATS_EVERY = timedelta(minutes=10)
STATS_ON_OPEN = timedelta(minutes=2)
ATTENTION_FOR = timedelta(minutes=2)
DISMISS_FOR = timedelta(days=1)
ACTIVITY_DAYS = 90
ACTIVITY_LIMIT = 50
WAIT_SECONDS = 2.5
"""How long Home waits for apps. Later answers are kept for next time."""

LEVELS = {"urgent": "danger", "normal": "warning", "info": "accent"}
_KEY = re.compile(r"[^a-z0-9_.-]+")


def quick_http(method: str, url: str, headers: dict[str, str], body: bytes | None) -> tuple[int, bytes]:
    request = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(
            request, timeout=WAIT_SECONDS + 1
        ) as response:  # the app's internal address
            return int(response.status), response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except (OSError, ValueError) as exc:
        return 0, str(exc).encode()


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _older(value: str | None, age: timedelta, at: datetime) -> bool:
    if not value:
        return True
    return datetime.fromisoformat(value.replace("Z", "+00:00")) < at - age


def call(
    settings: Settings,
    conn: sqlite3.Connection,
    transport: Transport,
    app: sqlite3.Row,
    path: str,
    claims: dict[str, str] | None = None,
) -> Any:
    """GET `path` from the app, signed. Raises on anything but a 2xx with JSON."""
    key = ensure_signing_key(settings)
    install = conn.execute("SELECT install_id FROM install").fetchone()["install_id"]
    token = jws.sign(key, {"iss": install, "aud": app["slug"], "sub": "studiohub", **(claims or {})})
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    status, reply = transport("GET", app["upstream"].rstrip("/") + path, headers, None)
    if not 200 <= status < 300:
        raise RuntimeError(f"answered {status or 'nothing'}: {reply[:120].decode(errors='replace')}")
    return json.loads(reply)


def _parallel(jobs: list[Callable[[], None]], timeout: float) -> None:
    if not jobs:
        return
    pool = ThreadPoolExecutor(max_workers=min(8, len(jobs)), thread_name_prefix="studiohub-home")
    futures = [pool.submit(job) for job in jobs]
    wait(futures, timeout=timeout)
    pool.shutdown(wait=False)  # late answers still land in the cache for next time


# ------------------------------------------------------------------------------------ figures


def _figures(reply: Any) -> dict[str, dict[str, Any]]:
    raw = reply.get("stats", reply) if isinstance(reply, dict) else {}
    figures: dict[str, dict[str, Any]] = {}
    for key, value in raw.items() if isinstance(raw, dict) else []:
        if not isinstance(key, str) or len(key) > 60:
            continue
        if isinstance(value, dict):
            number = value.get("value")
            text = value.get("text")
        else:
            number, text = value, None
        if number is not None and not isinstance(number, int | float):
            number = None
        figures[key] = {"value": number, "text": str(text)[:40] if text is not None else None}
    return figures


def refresh_stats(
    settings: Settings, database: Path, transport: Transport, account: sqlite3.Row, app: sqlite3.Row
) -> None:
    """Fetch one app's figures for one account into `app_stats`. Its own connection: it may run
    on a worker thread."""
    from .db import connect

    conn = connect(database)
    try:
        try:
            reply = call(settings, conn, transport, app, f"/_studio/accounts/{account['username']}/stats")
            data, error = _figures(reply), ""
        except Exception as exc:
            data, error = {}, str(exc)[:300]
            log.info("No figures from %s for %s: %s", app["slug"], account["username"], error)
        with transaction(conn):
            conn.execute(
                "INSERT INTO app_stats (account_id, app_id, data, error, fetched_at) VALUES (?, ?, ?, ?, ?)"
                " ON CONFLICT (account_id, app_id) DO UPDATE SET data = excluded.data,"
                " error = excluded.error, fetched_at = excluded.fetched_at",
                (account["id"], app["id"], json.dumps(data), error, now()),
            )
    finally:
        conn.close()


def _with_stats(
    conn: sqlite3.Connection, account_id: str | None = None
) -> list[tuple[sqlite3.Row, sqlite3.Row]]:
    """(account, app) pairs where the app declares figures."""
    sql = (
        "SELECT ac.id AS account_id, a.id AS app_id FROM account_apps aa"
        " JOIN accounts ac ON ac.id = aa.account_id JOIN apps a ON a.id = aa.app_id"
        " WHERE a.status = 'installed' AND ac.status = 'active'"
    )
    rows = conn.execute(
        sql + (" AND ac.id = ?" if account_id else ""), (account_id,) if account_id else ()
    ).fetchall()
    pairs = []
    for row in rows:
        app = conn.execute("SELECT * FROM apps WHERE id = ?", (row["app_id"],)).fetchone()
        if apps.manifest_of(app).stats:
            account = conn.execute("SELECT * FROM accounts WHERE id = ?", (row["account_id"],)).fetchone()
            pairs.append((account, app))
    return pairs


def stale_stats(
    conn: sqlite3.Connection, age: timedelta, account_id: str | None = None, at: datetime | None = None
) -> list[tuple[sqlite3.Row, sqlite3.Row]]:
    moment = at or datetime.now(UTC)
    stale = []
    for account, app in _with_stats(conn, account_id):
        row = conn.execute(
            "SELECT fetched_at FROM app_stats WHERE account_id = ? AND app_id = ?", (account["id"], app["id"])
        ).fetchone()
        if _older(row["fetched_at"] if row else None, age, moment):
            stale.append((account, app))
    return stale


def refresh_due(settings: Settings, conn: sqlite3.Connection, transport: Transport) -> int:
    """The job runner's every-10-minutes fetch. Returns how many were asked."""
    due = stale_stats(conn, STATS_EVERY)
    _parallel(
        [partial(refresh_stats, settings, settings.database_path, transport, a, p) for a, p in due],
        timeout=30,
    )
    return len(due)


def tiles(
    settings: Settings, conn: sqlite3.Connection, transport: Transport, user_id: str, account_id: str
) -> list[dict[str, Any]]:
    """The person's apps, each with up to two figures their role in it allows."""
    stale = stale_stats(conn, STATS_ON_OPEN, account_id)
    granted = apps.grants_for_user(conn, user_id)
    _parallel(
        [
            partial(refresh_stats, settings, settings.database_path, transport, a, p)
            for a, p in stale
            if p["slug"] in granted
        ],
        timeout=WAIT_SECONDS,
    )
    result = []
    for row in apps.account_apps(conn, account_id):
        role = granted.get(row["slug"])
        if role is None:
            continue
        manifest = apps.manifest_of(row)
        allowed = [s for s in manifest.stats if s.roles is None or role in s.roles]
        cached = conn.execute(
            "SELECT data, error, fetched_at FROM app_stats WHERE account_id = ? AND app_id = ?",
            (account_id, row["id"]),
        ).fetchone()
        data = json.loads(cached["data"]) if cached else {}
        picked = conn.execute(
            "SELECT stats FROM home_tiles WHERE user_id = ? AND app_id = ?", (user_id, row["id"])
        ).fetchone()
        allowed_ids = [s.id for s in allowed]
        chosen = [s for s in json.loads(picked["stats"]) if s in allowed_ids] if picked else allowed_ids[:2]
        figures = []
        for stat in allowed:
            if stat.id not in chosen or stat.id not in data:
                continue
            value = data[stat.id]
            figures.append(
                {
                    "id": stat.id,
                    "label": stat.label,
                    "format": stat.format,
                    "value": value.get("value"),
                    "text": value.get("text"),
                    "link": _inside(row["slug"], stat.link),
                }
            )
        role_names = {r.id: r.name for r in manifest.roles}
        result.append(
            {
                "slug": row["slug"],
                "name": row["name"],
                "path": f"/{row['slug']}/",
                "icon": manifest.icon,
                "role": role_names.get(role, role),
                "figures": figures,
                "available": [{"id": s.id, "label": s.label} for s in allowed],
                "chosen": chosen,
                "unavailable": bool(cached and cached["error"]) if allowed else False,
            }
        )
    return result


def choose(
    conn: sqlite3.Connection, user_id: str, app: sqlite3.Row, role: str, stats: list[str]
) -> list[str]:
    allowed = [s.id for s in apps.manifest_of(app).stats if s.roles is None or role in s.roles]
    chosen = [s for s in dict.fromkeys(stats) if s in allowed][:2]
    with transaction(conn):
        conn.execute(
            "INSERT INTO home_tiles (user_id, app_id, stats) VALUES (?, ?, ?)"
            " ON CONFLICT (user_id, app_id) DO UPDATE SET stats = excluded.stats",
            (user_id, app["id"], json.dumps(chosen)),
        )
    return chosen


def _inside(slug: str, link: Any) -> str:
    """An app's link, kept inside the app: "/ledger/invoices" or "invoices" both give /ledger/invoices."""
    if not isinstance(link, str) or not link or "//" in link or ".." in link or "\\" in link:
        return f"/{slug}/"
    if link.startswith(f"/{slug}/") or link == f"/{slug}":
        return link[:300]
    return f"/{slug}/{link.lstrip('/')}"[:300]


# ---------------------------------------------------------------------------- needs attention


def _items(slug: str, reply: Any) -> list[dict[str, Any]]:
    raw = reply.get("items", []) if isinstance(reply, dict) else reply
    items = []
    for item in raw[:20] if isinstance(raw, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("text"), str) or not item["text"].strip():
            continue
        count = item.get("count")
        count = count if isinstance(count, int) and count >= 0 else 0
        if count == 0 and "count" in item:
            continue  # nothing to do
        key = _KEY.sub("-", str(item.get("key") or item["text"]).lower())[:60].strip("-")
        items.append(
            {
                "key": f"{slug}:{key}",
                "tone": LEVELS.get(str(item.get("level")), "warning"),
                "title": item["text"].strip()[:120],
                "detail": str(item.get("detail", ""))[:200],
                "href": _inside(slug, item.get("link")),
                "app": slug,
                "count": count,
            }
        )
    return items


def _fetch_attention(
    settings: Settings, database: Path, transport: Transport, account: sqlite3.Row, app: sqlite3.Row,
    user_id: str, role: str,
) -> None:  # fmt: skip
    from .db import connect

    conn = connect(database)
    try:
        try:
            reply = call(
                settings, conn, transport, app,
                f"/_studio/accounts/{account['username']}/attention?user={quote(user_id)}",
                {"user": user_id, "role": role},
            )  # fmt: skip
            items = _items(app["slug"], reply)
        except Exception as exc:
            items = []
            log.info("No attention items from %s: %s", app["slug"], exc)
        with transaction(conn):
            conn.execute(
                "INSERT INTO app_attention (user_id, app_id, items, fetched_at) VALUES (?, ?, ?, ?)"
                " ON CONFLICT (user_id, app_id) DO UPDATE SET items = excluded.items,"
                " fetched_at = excluded.fetched_at",
                (user_id, app["id"], json.dumps(items), now()),
            )
    finally:
        conn.close()


def app_attention(
    settings: Settings, conn: sqlite3.Connection, transport: Transport, user_id: str, account_id: str
) -> list[dict[str, Any]]:
    """Items from the apps this person can open, from the 2-minute cache or asked now."""
    at = datetime.now(UTC)
    account = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
    granted = apps.grants_for_user(conn, user_id)
    asking = []
    for row in apps.account_apps(conn, account_id):
        if row["slug"] not in granted or not apps.manifest_of(row).attention:
            continue
        cached = conn.execute(
            "SELECT fetched_at FROM app_attention WHERE user_id = ? AND app_id = ?", (user_id, row["id"])
        ).fetchone()
        if _older(cached["fetched_at"] if cached else None, ATTENTION_FOR, at):
            asking.append((row, granted[row["slug"]]))
    _parallel(
        [
            partial(_fetch_attention, settings, settings.database_path, transport, account, a, user_id, r)
            for a, r in asking
        ],
        timeout=WAIT_SECONDS,
    )
    items: list[dict[str, Any]] = []
    for row in conn.execute(
        "SELECT c.items FROM app_attention c JOIN apps a ON a.id = c.app_id"
        " WHERE c.user_id = ? ORDER BY a.name",
        (user_id,),
    ).fetchall():
        items.extend(i for i in json.loads(row["items"]) if i.get("app") in granted)
    return items


_ORDER = {"danger": 0, "warning": 1, "accent": 2}


def merge(conn: sqlite3.Connection, user_id: str, *sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Hub and app items together, most urgent first, without those put aside for now."""
    at = _iso(datetime.now(UTC))
    put_aside = {
        r["key"]: r["count"]
        for r in conn.execute(
            "SELECT key, count FROM dismissed_attention WHERE user_id = ? AND until > ?", (user_id, at)
        ).fetchall()
    }
    merged = [i for source in sources for i in source]
    shown = [i for i in merged if i["key"] not in put_aside or int(i.get("count", 0)) > put_aside[i["key"]]]
    return sorted(shown, key=lambda i: _ORDER.get(str(i.get("tone")), 3))


def dismiss(conn: sqlite3.Connection, user_id: str, key: str, count: int) -> str:
    until = _iso(datetime.now(UTC) + DISMISS_FOR)
    with transaction(conn):
        conn.execute("DELETE FROM dismissed_attention WHERE user_id = ? AND until <= ?", (user_id, now()))
        conn.execute(
            "INSERT INTO dismissed_attention (user_id, key, count, until) VALUES (?, ?, ?, ?)"
            " ON CONFLICT (user_id, key) DO UPDATE SET count = excluded.count, until = excluded.until",
            (user_id, key[:100], max(0, count), until),
        )
    return until


# ---------------------------------------------------------------------------------- activity


def activity(conn: sqlite3.Connection, user_id: str, account_id: str) -> list[dict[str, Any]]:
    """The last 50 feed events in apps this person can open, and their role in each may see."""
    granted = apps.grants_for_user(conn, user_id)
    declared: dict[str, dict[str, list[str] | None]] = {}
    names: dict[str, str] = {}
    for row in apps.account_apps(conn, account_id):
        if row["slug"] in granted:
            declared[row["id"]] = {e.type: e.roles for e in apps.manifest_of(row).events if e.feed}
            names[row["id"]] = row["slug"]
    if not declared:
        return []
    since = _iso(datetime.now(UTC) - timedelta(days=ACTIVITY_DAYS))
    marks = ",".join("?" * len(declared))
    rows = conn.execute(
        "SELECT e.app_id, e.type, e.feed_text, e.link, e.occurred_at, e.received_at, a.name"
        " FROM events e JOIN apps a ON a.id = e.app_id"
        f" WHERE e.account_id = ? AND e.feed_text != '' AND e.received_at > ? AND e.app_id IN ({marks})"
        " ORDER BY COALESCE(e.occurred_at, e.received_at) DESC LIMIT 200",
        (account_id, since, *declared),
    ).fetchall()
    feed = []
    for row in rows:
        slug = names[row["app_id"]]
        types = declared[row["app_id"]]
        if row["type"] not in types:
            continue
        roles = types[row["type"]]
        if roles is not None and granted[slug] not in roles:
            continue
        feed.append(
            {
                "at": row["occurred_at"] or row["received_at"],
                "app": slug,
                "app_name": row["name"],
                "text": row["feed_text"],
                "link": _inside(slug, row["link"]) if row["link"] else f"/{slug}/",
            }
        )
        if len(feed) == ACTIVITY_LIMIT:
            break
    return feed


def trim(conn: sqlite3.Connection) -> int:
    """Activity is kept 90 days. Returns how many feed events went."""
    since = _iso(datetime.now(UTC) - timedelta(days=ACTIVITY_DAYS))
    gone = conn.execute("DELETE FROM events WHERE feed_text != '' AND received_at < ?", (since,)).rowcount
    conn.execute("DELETE FROM dismissed_attention WHERE until < ?", (now(),))
    return int(gone)
