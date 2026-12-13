"""App addresses (README "App addresses"): a host name of the business's own for some of an app's
public pages, like members.swanriveryoga.com for Members' member area.

1. The app declares what may go on one (`addresses` in its manifest: a root and a few paths, all
   public), and asks for a host name with `PUT /_hub/api/apps/{app}/accounts/{a}/addresses/{name}`.
2. **waiting:** the hub keeps it until the name points at this server (the same DNS check as the
   hub's own domain), checking again every five minutes.
3. **certificate:** then it adds a site block for the name to the shared Caddy, which gets the
   certificate. The block sends everything to the app with the account in X-Studio-Account (and
   X-Studio-Address: the host), outside the hub's sign-in check, so the app's own sign-in (Members'
   member sign-in) is what protects it. The app's `/_studio/` never answers there.
4. **live:** once the name answers over https.
5. **problem:** Caddy refused the name, or the server's Caddy isn't the hub's to change.

The app is told whenever its addresses change (a `PUT /_studio/accounts/{a}/addresses` job), and
can ask at any time. Taking an address away removes its block.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from . import apps
from .config import Settings
from .db import now, transaction
from .domain import HttpGet, Resolver, current, dns, normalise
from .edge import EdgeRefused, SiteWriter
from .errors import ProblemError
from .ids import new_id

log = logging.getLogger(__name__)

STATUSES = ("waiting", "certificate", "live", "problem")

NOT_OURS = "This server's web server isn't one StudioHub can change, so it can't serve the name."


@dataclass(frozen=True)
class Route:
    """One live (or certificate-getting) address, as the Caddyfile needs it."""

    host: str
    upstream: str
    slug: str
    root: str
    paths: tuple[str, ...]
    account: str
    account_id: str


def _declared(app: sqlite3.Row, name: str) -> apps.AddressDecl:
    found = next((a for a in apps.manifest_of(app).addresses if a.name == name), None)
    if found is None:
        raise ProblemError(404, "not-found", f"{app['name']} has no address called {name}", None)
    return found


def view(row: sqlite3.Row, settings: Settings) -> dict[str, Any]:
    record = dns(settings, lambda _: set(), row["host"])["record"]
    return {
        "name": row["name"],
        "host": row["host"],
        "url": f"https://{row['host']}",
        "status": row["status"],
        "detail": row["detail"],
        "record": record,
        "checked_at": row["checked_at"],
        "live_at": row["live_at"],
    }


def of_app(
    conn: sqlite3.Connection, settings: Settings, app_id: str, account_id: str
) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM app_addresses WHERE app_id = ? AND account_id = ? ORDER BY name", (app_id, account_id)
    ).fetchall()
    return [view(r, settings) for r in rows]


def routes(conn: sqlite3.Connection) -> list[Route]:
    """The addresses Caddy serves: those past the DNS check, for apps that are installed."""
    rows = conn.execute(
        "SELECT a.*, p.slug, p.upstream, p.manifest, p.name AS app_name, c.username"
        " FROM app_addresses a JOIN apps p ON p.id = a.app_id JOIN accounts c ON c.id = a.account_id"
        " WHERE a.status IN ('certificate', 'live') AND p.status = 'installed' AND p.upstream != ''"
        " AND c.status = 'active' ORDER BY a.host"
    ).fetchall()
    out = []
    for row in rows:
        declared = next((d for d in apps.manifest_of(row).addresses if d.name == row["name"]), None)
        if declared is None:  # the app's newer version dropped it
            continue
        out.append(Route(row["host"], row["upstream"], row["slug"], declared.root, tuple(declared.paths),
                         row["username"], row["account_id"]))  # fmt: skip
    return out


def _taken(settings: Settings, conn: sqlite3.Connection, host: str, own_id: str | None) -> str | None:
    """Why `host` can't be this address, or None."""
    hub = current(settings)
    if host == hub or (settings.domain and (host == settings.domain or host.endswith(f".{settings.domain}"))):
        return (
            "That's StudioHub's own address. Use a name of the business's own, like members.yourbusiness.com."
        )
    from .runner import mail_domain

    base = mail_domain(settings)
    if base and host in {f"{h}.{base}" for h in ("mail", "autoconfig", "autodiscover")}:
        return "That name is kept for email."
    other = conn.execute("SELECT id FROM app_addresses WHERE host = ?", (host,)).fetchone()
    if other is not None and other["id"] != own_id:
        return "Another app or account already uses that name."
    return None


def _notify(conn: sqlite3.Connection, app_id: str, account_id: str) -> None:
    from .jobs import enqueue

    enqueue(conn, "addresses", app_id, account_id)


def _set_status(conn: sqlite3.Connection, row: sqlite3.Row, status: str, detail: str = "") -> bool:
    if row["status"] == status and row["detail"] == detail:
        conn.execute("UPDATE app_addresses SET checked_at = ? WHERE id = ?", (now(), row["id"]))
        return False
    live_at = now() if status == "live" else None
    conn.execute(
        "UPDATE app_addresses SET status = ?, detail = ?, checked_at = ?, updated_at = ?,"
        " live_at = COALESCE(?, live_at) WHERE id = ?",
        (status, detail, now(), now(), live_at, row["id"]),
    )
    _notify(conn, row["app_id"], row["account_id"])
    return True


Write = Callable[[sqlite3.Connection], None]
"""Rewrites the hub's site in the shared Caddy from the database (runner.routes_config)."""


def writer(settings: Settings, write: SiteWriter | None) -> Write | None:
    if write is None:
        return None

    def rewrite(conn: sqlite3.Connection) -> None:
        from .runner import routes_config

        write(routes_config(settings, conn))

    return rewrite


def check(
    settings: Settings,
    conn: sqlite3.Connection,
    row: sqlite3.Row,
    *,
    resolver: Resolver,
    write: Write | None,
    get: HttpGet,
) -> sqlite3.Row:
    """Move one address on as far as it can go now. Returns it as it is afterwards."""
    if row["status"] in ("waiting", "problem"):
        checked = dns(settings, resolver, row["host"])
        if not checked["ok"]:
            detail = (
                f"{row['host']} points at {', '.join(checked['found'])}, not this server"
                f" ({checked['expected']})."
                if checked["found"]
                else f"Waiting for the DNS record for {row['host']}. New records can take a while to work."
            )
            with transaction(conn):
                _set_status(conn, row, "waiting", detail)
        elif write is None:
            with transaction(conn):
                _set_status(conn, row, "problem", NOT_OURS)
        else:
            with transaction(conn):
                _set_status(conn, row, "certificate", "Getting a certificate for it.")
            try:
                write(conn)
            except EdgeRefused as exc:
                with transaction(conn):
                    fresh = _row(conn, row["id"])
                    _set_status(conn, fresh, "problem", f"The server's Caddy refused it: {str(exc)[:200]}")
                write(conn)
    row = _row(conn, row["id"])
    if row["status"] == "certificate":
        status, _ = get(f"https://{row['host']}/")
        if status:  # anything at all over https: the certificate works
            with transaction(conn):
                _set_status(conn, row, "live")
    return _row(conn, row["id"])


def _row(conn: sqlite3.Connection, address_id: str) -> sqlite3.Row:
    row: sqlite3.Row = conn.execute("SELECT * FROM app_addresses WHERE id = ?", (address_id,)).fetchone()
    return row


def put(
    settings: Settings,
    conn: sqlite3.Connection,
    app: sqlite3.Row,
    account: sqlite3.Row,
    name: str,
    host: str,
    *,
    resolver: Resolver,
    write: Write | None,
    get: HttpGet,
) -> dict[str, Any]:
    """Give the app's address `name` the host name `host` (replacing any it had)."""
    _declared(app, name)
    host = normalise(host)
    existing = conn.execute(
        "SELECT * FROM app_addresses WHERE app_id = ? AND account_id = ? AND name = ?",
        (app["id"], account["id"], name),
    ).fetchone()
    problem = _taken(settings, conn, host, existing["id"] if existing else None)
    if problem:
        raise ProblemError(409, "address-taken", "That name can't be used", problem)
    if existing is not None and existing["host"] == host:
        return view(check(settings, conn, existing, resolver=resolver, write=write, get=get), settings)
    was_served = existing is not None and existing["status"] in ("certificate", "live")
    with transaction(conn):
        if existing is not None:
            conn.execute("DELETE FROM app_addresses WHERE id = ?", (existing["id"],))
        address_id = new_id("address")
        conn.execute(
            "INSERT INTO app_addresses (id, account_id, app_id, name, host, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (address_id, account["id"], app["id"], name, host, now(), now()),
        )
        _notify(conn, app["id"], account["id"])
    if was_served and write is not None:
        write(conn)  # the old name's block goes
    return view(
        check(settings, conn, _row(conn, address_id), resolver=resolver, write=write, get=get), settings
    )


def remove(
    conn: sqlite3.Connection, app: sqlite3.Row, account: sqlite3.Row, name: str, *, write: Write | None
) -> bool:
    row = conn.execute(
        "SELECT * FROM app_addresses WHERE app_id = ? AND account_id = ? AND name = ?",
        (app["id"], account["id"], name),
    ).fetchone()
    if row is None:
        return False
    with transaction(conn):
        conn.execute("DELETE FROM app_addresses WHERE id = ?", (row["id"],))
        _notify(conn, app["id"], account["id"])
    if row["status"] in ("certificate", "live") and write is not None:
        write(conn)
    return True


def check_due(
    settings: Settings, conn: sqlite3.Connection, *, resolver: Resolver, write: Write | None, get: HttpGet
) -> int:
    """Every address not yet live, again (housekeeping, every five minutes). Returns how many."""
    rows = conn.execute("SELECT * FROM app_addresses WHERE status != 'live' ORDER BY created_at").fetchall()
    for row in rows:
        try:
            check(settings, conn, row, resolver=resolver, write=write, get=get)
        except Exception:
            log.exception("Checking the address %s failed", row["host"])
    return len(rows)
