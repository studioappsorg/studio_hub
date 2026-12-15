"""Search everywhere (design §7.4): one box, every app the person can open, plus the hub's own.

The hub asks each app the person can open, in parallel, and waits 800 ms; an app that answers
later is left out of this search, never holding up the rest. Each app filters by the person's
role there (the signed token carries their hub ID and app role), with the code behind its own
search box. The hub adds its own: its screens, "Open <app>", and (for admins) people.

Contract 2 reply:
  GET /_studio/accounts/{a}/search?q=&user=&limit=
    {"results": [{"type": "invoice", "title": "INV-0042", "subtitle": "Sam Lee · $1,250.00",
                  "link": "/ledger/invoices/inv_1"}]}
"""

from __future__ import annotations

import logging
import sqlite3
from concurrent.futures import ThreadPoolExecutor, wait
from typing import Any
from urllib.parse import quote

from . import apps
from .config import Settings
from .dashboard import Transport, _inside, call

log = logging.getLogger("studiohub")

WAIT_SECONDS = 0.8
LIMIT = 8
_pool = ThreadPoolExecutor(max_workers=12, thread_name_prefix="studiohub-search")

# The hub's own screens: (title, where, who: everyone | admin | owner, self-hosted only, words).
SCREENS: list[tuple[str, str, str, bool, str]] = [
    ("Home", "/", "everyone", False, "dashboard start"),
    ("Your account", "/me", "everyone", False, "details profile name email"),
    ("Your password", "/me/password", "everyone", False, "change sign in security"),
    ("Your devices", "/me/devices", "everyone", False, "sessions signed in phones computers"),
    ("Appearance", "/me/appearance", "everyone", False, "light dark theme colours buttons"),
    ("People", "/people", "admin", False, "users team invite members roles access"),
    ("Add someone", "/people/new", "admin", False, "invite person user team member"),
    ("Role names", "/people/roles", "admin", False, "roles names"),
    ("Teams", "/people/teams", "admin", False, "teams groups departments"),
    ("Apps", "/apps", "admin", False, "running health log"),
    ("Add or update apps", "/apps/add", "owner", True, "install remove update catalog version"),
    ("Automations", "/automations", "admin", False, "when then steps"),
    ("Business details", "/business", "admin", False, "settings profile name address phone"),
    ("Logo and colours", "/business/logo", "admin", False, "branding accent email footer"),
    ("Country and money", "/business/country", "admin", False, "currency time zone dates regional"),
    ("Tax", "/business/tax", "admin", False, "gst vat abn"),
    ("Your website", "/business/website", "admin", False, "address embed"),
    ("Email", "/settings/email", "owner", False, "mail smtp server sending from reply settings"),
    ("Sent email", "/settings/sent", "admin", False, "log failed"),
    ("Backups", "/settings/backups", "admin", False, "restore download copy"),
    ("Backup settings", "/settings/backup-settings", "owner", True, "schedule off-site"),
    ("Updates", "/settings/updates", "owner", True, "automatic update window version"),
    ("Domain", "/settings/domain", "owner", True, "server address dns certificate move"),
    ("History", "/settings/history", "admin", False, "audit log activity who changed"),
    ("Delete this account", "/settings/account", "owner", False, "support close"),
]


def _matches(q: str, *texts: str) -> bool:
    words = q.lower().split()
    haystack = " ".join(texts).lower()
    return all(w in haystack for w in words)


def hub_results(settings: Settings, conn: sqlite3.Connection, person: Any, q: str) -> list[dict[str, Any]]:
    admin = person.role in ("owner", "admin")
    results: list[dict[str, Any]] = []
    granted = apps.grants_for_user(conn, person.user_id)
    for row in apps.account_apps(conn, person.account_id):
        if row["slug"] in granted and _matches(q, row["name"], row["slug"], "open app"):
            results.append({"type": "app", "title": f"Open {row['name']}", "subtitle": "App",
                            "link": f"/{row['slug']}/", "app": row["slug"]})  # fmt: skip
    for title, where, who, self_hosted, words in SCREENS:
        if (who == "admin" and not admin) or (who == "owner" and person.role != "owner"):
            continue
        if self_hosted and settings.hosted:
            continue
        if _matches(q, title, words):
            results.append({"type": "screen", "title": title, "subtitle": "StudioHub", "link": where})
    if admin and len(q.strip()) >= 2:
        like = f"%{q.strip().lower()}%"
        for row in conn.execute(
            "SELECT u.id, u.name, u.email, r.role FROM users u JOIN account_roles r ON r.user_id = u.id"
            " WHERE u.account_id = ? AND (lower(u.name) LIKE ? OR lower(u.email) LIKE ?)"
            " ORDER BY u.name LIMIT 5",
            (person.account_id, like, like),
        ).fetchall():
            role = str(row["role"]).title()
            results.append(
                {"type": "person", "title": row["name"] or row["email"],
                 "subtitle": f"{row['email']} · {role}", "link": f"/people/{row['id']}"}
            )  # fmt: skip
        for row in conn.execute(
            "SELECT id, name FROM teams WHERE account_id = ? AND lower(name) LIKE ? ORDER BY name LIMIT 3",
            (person.account_id, like),
        ).fetchall():
            results.append(
                {
                    "type": "team",
                    "title": row["name"],
                    "subtitle": "Team",
                    "link": f"/people/teams/{row['id']}",
                }
            )
    return results[:LIMIT]


def _results(slug: str, reply: Any) -> list[dict[str, Any]]:
    raw = reply.get("results", []) if isinstance(reply, dict) else []
    found = []
    for item in raw[:LIMIT] if isinstance(raw, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("title"), str) or not item["title"].strip():
            continue
        found.append({
            "type": str(item.get("type", ""))[:30],
            "title": item["title"].strip()[:120],
            "subtitle": str(item.get("subtitle") or "")[:160],
            "link": _inside(slug, item.get("link")),
        })  # fmt: skip
    return found


def everywhere(
    settings: Settings,
    conn: sqlite3.Connection,
    transport: Transport,
    person: Any,
    q: str,
    limit: int = LIMIT,
) -> dict[str, Any]:
    """The hub's own results and each app's, grouped by app. Apps later than 800 ms are named in
    `slow`, so the box can say so."""
    granted = apps.grants_for_user(conn, person.user_id)
    account = conn.execute("SELECT username FROM accounts WHERE id = ?", (person.account_id,)).fetchone()
    asking = []
    for row in apps.account_apps(conn, person.account_id):
        role = granted.get(row["slug"])
        if role is None or not apps.manifest_of(row).search:
            continue
        path = (
            f"/_studio/accounts/{account['username']}/search?q={quote(q)}"
            f"&user={quote(person.user_id)}&limit={limit}"
        )
        claims = {"user": person.user_id, "role": role}
        asking.append((row, _pool.submit(_ask, settings, transport, row, path, claims)))
    done, _ = wait([f for _, f in asking], timeout=WAIT_SECONDS)
    groups, slow = [], []
    for row, future in asking:
        if future not in done:
            future.cancel()
            slow.append(row["name"])
            continue
        try:
            found = _results(row["slug"], future.result())
        except Exception as exc:
            log.info("No search results from %s: %s", row["slug"], exc)
            continue
        if found:
            manifest = apps.manifest_of(row)
            groups.append(
                {"app": row["slug"], "name": row["name"], "icon": manifest.icon, "results": found[:limit]}
            )
    return {"query": q, "hub": hub_results(settings, conn, person, q), "groups": groups, "slow": slow}


def _ask(
    settings: Settings, transport: Transport, app: sqlite3.Row, path: str, claims: dict[str, str]
) -> Any:
    """One app's answer, on a worker thread with its own connection (for the install id)."""
    from .db import connect

    conn = connect(settings.database_path)
    try:
        return call(settings, conn, transport, app, path, claims)
    finally:
        conn.close()
