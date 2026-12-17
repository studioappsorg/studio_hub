"""Which account a request is for, and the address people use for it.

Self-hosted: the install's one account, at the hub's own address.
Hosted: the account is the subdomain, `acme.getstudioapps.com` → acme. The bare domain
(and www) is the public signup page, and belongs to no account.
"""

from __future__ import annotations

import sqlite3
from urllib.parse import urlsplit

from fastapi import Request

from . import usernames
from .config import Settings


def request_host(request: Request) -> str:
    """The host the person asked for. Behind Caddy that's the Host header; X-Forwarded-Host
    is used when present (Caddy sets it, including on forward_auth calls)."""
    forwarded = request.headers.get("x-forwarded-host", "").split(",")[0].strip()
    host = forwarded or request.headers.get("host", "")
    return host.rsplit(":", 1)[0].lower() if not host.startswith("[") else host.lower()


def subdomain(settings: Settings, request: Request) -> str | None:
    """The account username in the address, or None for the bare domain or a foreign host."""
    host, domain = request_host(request), settings.domain
    if not domain or not host.endswith("." + domain):
        return None
    name = host[: -len(domain) - 1]
    if host == settings.signup_host:
        return None
    return name if usernames.problem(name) is None or name == "www" else None


def is_signup_host(settings: Settings, request: Request) -> bool:
    if not settings.hosted:
        return False
    host = request_host(request)
    if settings.signup_host:
        return host == settings.signup_host
    return host in (settings.domain, "www." + settings.domain)


def current_account(conn: sqlite3.Connection, request: Request) -> sqlite3.Row | None:
    """The account this request is addressed to, or None (not set up yet; signup page; no
    such account)."""
    settings: Settings = request.app.state.settings
    if settings.hosted:
        name = subdomain(settings, request)
        if not name or name == "www":
            return None
        row: sqlite3.Row | None = conn.execute(
            "SELECT * FROM accounts WHERE username = ? AND status = 'active'", (name,)
        ).fetchone()
        return row
    first: sqlite3.Row | None = conn.execute(
        "SELECT * FROM accounts WHERE status = 'active' ORDER BY created_at LIMIT 1"
    ).fetchone()
    return first


def account_url(settings: Settings, account: sqlite3.Row) -> str:
    """The address people use for this account, for links in emails. Self-hosted: the
    hub's own address. Hosted: the account's subdomain, same scheme and port as the hub's."""
    if not settings.hosted:
        return settings.base_url
    parts = urlsplit(settings.base_url)
    port = f":{parts.port}" if parts.port else ""
    return f"{parts.scheme}://{account['username']}.{settings.domain}{port}"
