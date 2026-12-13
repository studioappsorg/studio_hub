"""Changing the hub's domain after setup (design §9, Settings > Domain). Self-hosted only.

1. **DNS:** the new domain has to point at this server (the wizard's check).
2. **Certificate:** the hub's site in the shared Caddy answers on both domains for a moment, and
   the hub asks for `https://<new>/_hub/health`. That only works once Caddy has a certificate,
   so nobody is sent to an address that doesn't work yet. If it doesn't answer, the site is
   put back as it was and nothing has changed.
3. **Switch-over:** the new domain becomes the hub's; the old one redirects to it for 30 days
   (a temporary redirect, so undoing it isn't defeated by browsers remembering a permanent one).
   The address is saved, and each app gets a `reconfigure_app` job that recreates its container
   with the new base URL once the hub has restarted with it.
4. **Undo:** within the 30 days, the previous domain can be put back the same way.

Passkeys belong to a domain, so the screen warns that they'll need adding again.
"""

from __future__ import annotations

import dataclasses
import re
import socket
import sqlite3
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from .config import Settings, save_settings
from .db import now, transaction
from .edge import EdgeRefused, SiteWriter
from .errors import ProblemError

REDIRECT_DAYS = 30
"""How long the old domain redirects, and how long the change can be undone."""

CERTIFICATE_WAIT = 90.0
"""Seconds to wait for Caddy to get the new domain's certificate."""

_HOSTNAME = re.compile(r"^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")

Resolver = Callable[[str], set[str]]
HttpGet = Callable[[str], tuple[int, bytes]]


def resolve(domain: str) -> set[str]:
    try:
        return {str(info[4][0]) for info in socket.getaddrinfo(domain, None)}
    except OSError:
        return set()


def normalise(value: str) -> str:
    """A domain as people type it (with https://, a slash, capitals) as the hub keeps it."""
    domain = value.strip().lower().removeprefix("https://").removeprefix("http://").strip("/")
    if not _HOSTNAME.match(domain):
        raise ProblemError(
            422, "bad-domain", "That isn't a domain name", "For example: studio.yourbusiness.com"
        )
    return domain


def dns(settings: Settings, resolver: Resolver, domain: str) -> dict[str, Any]:
    """Whether `domain` points at this server, and the record to add if it doesn't."""
    found = sorted(resolver(domain))
    expected = settings.public_ip
    return {
        "domain": domain,
        "expected": expected,
        "found": found,
        "ok": bool(found) and (not expected or expected in found),
        "record": {"type": "A", "name": domain, "value": expected or "this server's IP address"},
    }


def current(settings: Settings) -> str:
    """The hub's domain, or "" while it's still reached by the server's IP address."""
    site = settings.caddy_site.split(",", 1)[0].strip()
    return "" if not site or site.startswith((":", "http://")) else site


def _state(conn: sqlite3.Connection, key: str) -> str:
    row = conn.execute("SELECT value FROM server_state WHERE key = ?", (key,)).fetchone()
    return str(row["value"]) if row else ""


def _set(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO server_state (key, value) VALUES (?, ?)"
        " ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def _when(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def previous(conn: sqlite3.Connection, at: datetime | None = None) -> tuple[str, datetime] | None:
    """The domain before the last change and when the redirect from it ends, while it lasts."""
    domain, changed = _state(conn, "domain_previous"), _state(conn, "domain_changed_at")
    if not domain or not changed:
        return None
    until = _when(changed) + timedelta(days=REDIRECT_DAYS)
    return (domain, until) if (at or datetime.now(UTC)) < until else None


def moved_from(conn: sqlite3.Connection, site: str) -> tuple[str, ...]:
    """Earlier domains that still redirect to `site`."""
    earlier = previous(conn)
    return (earlier[0],) if earlier and earlier[0] != site.split(",", 1)[0].strip() else ()


def view(settings: Settings, conn: sqlite3.Connection) -> dict[str, Any]:
    earlier = previous(conn)
    moving = conn.execute(
        "SELECT COUNT(*) FROM installs WHERE type = 'reconfigure_app' AND status IN ('pending', 'running')"
    ).fetchone()[0]
    return {
        "domain": current(settings),
        "address": settings.base_url,
        "public_ip": settings.public_ip,
        "caddy_managed": bool(settings.edge_sites_dir),
        "previous": earlier[0] if earlier else None,
        "redirect_until": earlier[1].isoformat(timespec="seconds").replace("+00:00", "Z")
        if earlier
        else None,
        "can_undo": earlier is not None,
        "apps_moving": int(moving),
        "app_addresses": [
            {
                "app": r["app"],
                "account": r["account"],
                "host": r["host"],
                "status": r["status"],
                "detail": r["detail"],
            }
            for r in conn.execute(
                "SELECT a.host, a.status, a.detail, p.name AS app, c.username AS account FROM app_addresses a"
                " JOIN apps p ON p.id = a.app_id JOIN accounts c ON c.id = a.account_id ORDER BY a.host"
            )
        ],
    }


def _answers(get: HttpGet, domain: str, wait: float, poll: float) -> bool:
    deadline = time.monotonic() + wait
    while True:
        status, _ = get(f"https://{domain}/_hub/health")
        if status == 200:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(poll)


def change(
    settings: Settings,
    conn: sqlite3.Connection,
    domain: str,
    *,
    resolver: Resolver,
    write: SiteWriter | None,
    get: HttpGet,
    by: str | None,
    wait: float = CERTIFICATE_WAIT,
    poll: float = 3.0,
) -> dict[str, Any]:
    """Move the hub (and its apps) to `domain`. Returns what the screen shows next."""
    from .runner import request, routes_config

    if settings.hosted:
        raise ProblemError(404, "not-found", "Not found", None)
    old = current(settings)
    if domain == old:
        raise ProblemError(409, "same-domain", "That's already the hub's domain", None)
    checked = dns(settings, resolver, domain)
    if not checked["ok"]:
        detail = (
            f"It points at {', '.join(checked['found'])}, not {checked['expected']}."
            if checked["found"]
            else "Add the DNS record first. New records can take a few minutes to work."
        )
        raise ProblemError(409, "dns-not-ready", "The domain doesn't point at this server yet", detail)

    if write is not None:
        # Both domains for a moment, so the check below can reach the new one.
        both = f"{domain}, {old}" if old else domain
        try:
            write(routes_config(dataclasses.replace(settings, caddy_site=both), conn))
        except EdgeRefused as exc:
            raise ProblemError(
                502, "edge-refused", "The server's Caddy refused that address", str(exc)
            ) from exc
        if not _answers(get, domain, wait, poll):
            write(routes_config(settings, conn))
            raise ProblemError(
                502, "no-certificate", "The new domain didn't answer securely",
                f"Caddy couldn't get a certificate for {domain} within {int(wait)} seconds, so"
                " nothing has changed. Check the DNS record, and that ports 80 and 443 are open,"
                " then try again.",
            )  # fmt: skip

    base_url = f"https://{domain}"
    with transaction(conn):
        if old:
            _set(conn, "domain_previous", old)
            _set(conn, "domain_changed_at", now())
        moving = conn.execute(
            "SELECT slug, image FROM apps WHERE status = 'installed' AND container != '' ORDER BY slug"
        ).fetchall()
        # Earlier moves that haven't run are replaced by this one.
        conn.execute(
            "UPDATE installs SET status = 'failed', log = 'Replaced by a later domain change',"
            " finished_at = ? WHERE type = 'reconfigure_app' AND status = 'pending'",
            (now(),),
        )
        for app in moving:
            request(conn, "reconfigure_app", app["slug"], app["image"], by, base_url=base_url)
    if write is not None:
        write(routes_config(dataclasses.replace(settings, caddy_site=domain), conn))
    save_settings(settings.settings_file, {"STUDIOHUB_BASE_URL": base_url, "STUDIOHUB_CADDY_SITE": domain})
    return {"domain": domain, "previous": old or None, "next_url": f"{base_url}/", "apps": len(moving)}


def expire(conn: sqlite3.Connection, at: datetime | None = None) -> bool:
    """Once the 30 days are over, forget the old domain. Returns True when the routes need
    writing again without its redirect."""
    if not _state(conn, "domain_previous") or previous(conn, at) is not None:
        return False
    with transaction(conn):
        conn.execute("DELETE FROM server_state WHERE key IN ('domain_previous', 'domain_changed_at')")
    return True
