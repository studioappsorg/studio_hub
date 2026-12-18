"""The gateway check: Caddy asks the hub about every request to an app path.

Caddy's `forward_auth` sends the hub a GET carrying the original request's headers
(including its cookies) plus X-Forwarded-Method and X-Forwarded-Uri. The hub answers:

- 200 with X-Studio-* headers: let it through, and tell the app who this is.
- 200 with only the account: a public path of the app (an unsubscribe link, a webhook),
  or a script calling the app's API with the app's own key; the app checks the key.
  The other headers come empty, and apps treat an empty X-Studio-* header as absent.
- 404 for /<app>/_studio/…: those endpoints are for the hub alone, never a browser.
- 302 to the sign-in page, or to "no access": the browser follows it.
- 401/403/404 problem JSON: for requests that aren't page loads.

Caddy strips any X-Studio-* header the browser sent before asking, and copies only the
hub's answer onto the request to the app, so an app can trust these headers as long as
it accepts them only from the gateway.
"""

from __future__ import annotations

import hmac
import sqlite3
from typing import Any
from urllib.parse import quote, urlsplit

from fastapi import Request
from studioapps import customers

from . import accounts, apps
from .tenancy import current_account

HEADERS = (
    "X-Studio-Account",
    "X-Studio-Account-Id",
    "X-Studio-User",
    "X-Studio-Email",
    "X-Studio-Name",
    "X-Studio-Role",
    "X-Studio-Csrf",
    "X-Studio-Customer",
    "X-Studio-Customer-Email",
    "X-Studio-Customer-Name",
    "X-Studio-Customer-Csrf",
)
"""Every header the hub may send to an app. The Caddyfile copies exactly these."""

HOST_PATHS = ("/.well-known/*", "/mail/config-v1.1.xml", "/autodiscover/*", "/Autodiscover/*", "/dav/*")
"""What an app's own host names (`hosts` in the catalog) pass on: certificate checks, mail apps'
set-up, and WebDAV/CalDAV for desktops and phones (Inbox's files and calendars). Anything else
there is a 404."""

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class Verdict:
    """What the hub tells the gateway. `status` 200 lets the request through."""

    def __init__(
        self,
        status: int,
        headers: dict[str, str] | None = None,
        location: str | None = None,
        reason: str = "",
    ) -> None:
        self.status = status
        self.headers = headers or {}
        self.location = location
        self.reason = reason


def _wants_page(request: Request, method: str) -> bool:
    """A browser loading a page, which can follow a redirect; not a fetch from a script."""
    return method in ("GET", "HEAD") and "text/html" in request.headers.get("accept", "")


def _public(manifest: apps.Manifest, rest: str) -> bool:
    # "/my/" also covers "/my", which people type (the app sends it on to "/my/").
    return any(rest.startswith(prefix) or rest == prefix.rstrip("/") for prefix in manifest.public_paths)


def _customer(manifest: apps.Manifest, rest: str) -> bool:
    return any(rest.startswith(prefix) or rest == prefix.rstrip("/") for prefix in manifest.customer_paths)


def _customer_verdict(
    request: Request,
    conn: sqlite3.Connection,
    account: sqlite3.Row,
    method: str,
    account_only: dict[str, str],
) -> Verdict:
    """A customer path (F10): always let through, saying who the customer is when they're signed
    in to this account, so the app can show public pages to anyone and its own pages to customers
    (sending others to /_hub/customer/sign-in). Changes from a signed-in customer need their token."""
    token = request.cookies.get(customers.COOKIE, "")
    session = customers.load_session(conn, token, account["id"]) if token else None
    if session is None:
        return Verdict(200, headers=account_only)
    if method not in _SAFE_METHODS:
        sent = request.headers.get("x-csrf-token", "")
        if not (sent and hmac.compare_digest(sent, session.csrf_token)):
            return Verdict(403, reason="Missing security token. Reload the page and try again.")
    who = session.customer
    return Verdict(
        200,
        headers={
            **account_only,
            "X-Studio-Customer": who.id,
            "X-Studio-Customer-Email": who.email,
            "X-Studio-Customer-Name": quote(who.name),
            "X-Studio-Customer-Csrf": session.csrf_token,
        },
    )


def check(request: Request, conn: sqlite3.Connection) -> Verdict:
    method = request.headers.get("x-forwarded-method", "GET").upper()
    uri = request.headers.get("x-forwarded-uri", "/")
    path = urlsplit(uri).path
    slug, _, rest = path.lstrip("/").partition("/")
    rest = "/" + rest
    page = _wants_page(request, method)

    account = current_account(conn, request)
    app = apps.app_by_slug(conn, account["id"], slug) if account else None
    if account is None or app is None:
        return Verdict(404, reason="No such app here.")
    if account["delete_after"]:
        return Verdict(410, reason="This account is being deleted.")
    if rest.startswith("/_studio/") or rest == "/_studio":
        return Verdict(404, reason="Not found.")
    manifest = apps.manifest_of(app)
    # Every header is always sent, even empty: Caddy before 2.10 otherwise passes its own
    # unfilled placeholders to the app for headers the hub didn't send.
    account_only = {
        **dict.fromkeys(HEADERS, ""),
        "X-Studio-Account": account["username"],
        "X-Studio-Account-Id": account["id"],
    }
    if _customer(manifest, rest):
        return _customer_verdict(request, conn, account, method, account_only)
    if _public(manifest, rest):
        return Verdict(200, headers=account_only)
    if request.headers.get("authorization") and any(rest.startswith(p) for p in manifest.api_paths):
        return Verdict(200, headers=account_only)

    token = request.cookies.get(accounts.SESSION_COOKIE)
    session = accounts.load_session(conn, token) if token else None
    if session is None or session.account_id != account["id"]:
        if page:
            return Verdict(302, location=f"/?next={quote(uri, safe='/')}")
        return Verdict(401, reason="Please sign in.")

    role = apps.grants_for_user(conn, session.user_id).get(slug)
    if role is None:
        if page:
            return Verdict(302, location=f"/no-access?app={quote(app['name'])}")
        return Verdict(403, reason=f"You don't have access to {app['name']}.")

    if method not in _SAFE_METHODS:
        sent = request.headers.get("x-csrf-token", "")
        if not (sent and hmac.compare_digest(sent, session.csrf_token)):
            return Verdict(403, reason="Missing security token. Reload the page and try again.")

    return Verdict(
        200,
        headers={
            "X-Studio-Account": account["username"],
            "X-Studio-Account-Id": account["id"],
            "X-Studio-User": session.user_id,
            "X-Studio-Email": session.email,
            # Header values must be ASCII; names may not be, so they travel percent-encoded.
            "X-Studio-Name": quote(session.name),
            "X-Studio-Role": role,
            "X-Studio-Csrf": session.csrf_token,
        },
    )


def address_block(route: Any, shared: str = "") -> str:
    """An app address's site block (addresses.py): only the app, only its declared public pages,
    with the account it belongs to, and never the app's /_studio/."""
    upstream = route.upstream.removeprefix("http://")
    slug, root = route.slug, route.root.rstrip("/")
    lines = [
        f"\n# {route.host}: {slug}'s own address for {route.account} (App addresses).\n{route.host} {{\n",
        shared,
        "\trequest_header -X-Studio-*\n",
        f"\trequest_header X-Studio-Account {route.account}\n",
        f"\trequest_header X-Studio-Account-Id {route.account_id}\n",
        f"\trequest_header X-Studio-Address {route.host}\n",
        "\t@studio path /_studio /_studio/*\n",
        "\thandle @studio {\n\t\trespond 404\n\t}\n",
    ]
    for n, path in enumerate(route.paths):
        lines.append(f"\t@path{n} path {path}*\n")
        lines.append(
            f"\thandle @path{n} {{\n\t\trewrite * /{slug}{{uri}}\n\t\treverse_proxy {upstream}\n\t}}\n"
        )
    lines.append(f"\thandle {{\n\t\trewrite * /{slug}{root}{{uri}}\n\t\treverse_proxy {upstream}\n\t}}\n}}\n")
    return "".join(lines)


def caddyfile(
    rows: list[sqlite3.Row],
    *,
    site: str,
    hub: str,
    extra: str = "",
    snippet: str = "",
    redirect_from: str = "",
    moved_from: tuple[str, ...] = (),
    hosts: list[tuple[str, str]] | None = None,
    addresses: list[Any] | None = None,
) -> str:
    """Caddy configuration routing each app through the hub's check: one site block.

    `site` is the hub's address (":8000", "http://203.0.113.10", "studio.example.com");
    `hub` is where Caddy reaches the hub; `extra` goes inside the block (a tls block, say).
    Behind the shared Caddy (studio-edge), `snippet` names this site's log in the edge's
    shared `studio` settings, and `redirect_from` (the server's IP) sends visitors on to `site`.
    `site` may list more than one address ("new.example.com, old.example.com") while a domain
    change checks the new one; the first is the hub's own. `moved_from` lists the hub's earlier
    domains, which send visitors on with a temporary redirect, so undoing the change isn't
    defeated by browsers remembering a permanent one. `hosts` gives apps names of their own
    ("mail.acme.com, autoconfig.acme.com", upstream): Inbox's, for Let's Encrypt and mail apps.
    Those go to the app outside the hub's check, so only the paths for that, and never a
    browser's X-Studio-* headers. `addresses` are app addresses (addresses.Route): a business's
    own name for some of an app's public pages, its `/` the app's root.
    """
    primary = site.split(",", 1)[0].strip()
    copy = " ".join(HEADERS)
    blocks = []
    for row in rows:
        slug = row["slug"]
        blocks.append(
            f"""
\t# {row["name"]}
\tredir /{slug} /{slug}/ 308
\thandle /{slug}/* {{
\t\tforward_auth {hub} {{
\t\t\turi /_hub/auth
\t\t\tcopy_headers {copy}
\t\t}}
\t\treverse_proxy {row["upstream"].removeprefix("http://")}
\t}}"""
        )
    shared = f"\timport studio {snippet}\n" if snippet else ""
    inner = "".join(f"\t{line}\n" for line in extra.strip().splitlines()) if extra.strip() else ""
    header = (
        "# Written by StudioHub, which rewrites it whenever its apps change. Don't edit it here.\n"
        if snippet
        else "# Generated by StudioHub. Every app path goes through StudioHub's check first.\n"
    )
    moved = (
        f"\n# The server's address, from before it had a name.\n{redirect_from} {{\n"
        f"\tredir https://{primary}{{uri}} 308\n}}\n"
        if redirect_from
        else ""
    )
    moved += "".join(
        f"\n# StudioHub's earlier domain: visitors go on to the new one for 30 days.\n{old} {{\n"
        f"\tredir https://{primary}{{uri}} 302\n}}\n"
        for old in moved_from
    )
    moved += "".join(
        f"\n# {names.split(',', 1)[0]}: an app's own names, for Let's Encrypt and mail apps.\n{names} {{\n"
        f"{shared}\trequest_header -X-Studio-*\n"
        f"\t@mail path {' '.join(HOST_PATHS)}\n"
        f"\thandle @mail {{\n\t\treverse_proxy {upstream.removeprefix('http://')}\n\t}}\n"
        f"\thandle {{\n\t\trespond 404\n\t}}\n}}\n"
        for names, upstream in hosts or []
    )
    for route in addresses or []:
        moved += address_block(route, shared)
    return f"""{header}{site} {{
{shared}{inner}
\t# Never let a browser pretend to be the hub: drop any X-Studio-* header it sends.
\trequest_header -X-Studio-*
{"".join(blocks)}

\t# Everything else is StudioHub: sign-in, the dashboard and the account screens.
\thandle {{
\t\treverse_proxy {hub}
\t}}
}}
{moved}"""
