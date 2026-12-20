"""The account's customer sign-in (iteration F10, design §12.2), from studioapps.customers.

Customers (members, people booking, group members) aren't staff: they sign in at
`/_hub/customer/sign-in`, branded from Business > Branding, with their own cookie
(`studio_customer`), which staff pages ignore. The gateway then tells apps who the customer is on
their `customer_paths` (gateway.py). A password, or a link by email (which also makes the account
the first time); a forgotten password is just another link.

Joining a hub: `POST /_hub/customers/import/{slug}` (owner) takes an app's own customers,
from its `GET /_studio/accounts/{account}/customers/export` (studioapps.customers' export format),
merging by email and keeping passwords; with `?dry_run=true` it's the summary to show first.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Form, Path, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from studioapps import customers
from studioapps.customers import pages

from .. import apps, audit, business, dashboard, emailbrand, jws, messages
from ..config import Settings
from ..db import transaction
from ..deps import Db, Owner, client_ip
from ..errors import ProblemError
from ..keys import ensure_signing_key
from ..security import SafeMailer
from ..tenancy import account_url, current_account

router = APIRouter(tags=["Customers"])

SIGN_IN = "/_hub/customer/sign-in"


def _account(conn: sqlite3.Connection, request: Request) -> sqlite3.Row:
    account = current_account(conn, request)
    if account is None:
        raise ProblemError(404, "not-found", "Not found", None)
    return account


def _brand(conn: sqlite3.Connection, account: sqlite3.Row) -> pages.Brand:
    profile = business.section(conn, account["id"], "profile")
    branding = business.section(conn, account["id"], "branding")
    return pages.Brand(
        profile.business_name or account["display_name"],
        branding.accent or "#1f3a5f",
        branding.logo_light or "",
    )


def _set_cookie(response: Response, request: Request, token: str) -> None:
    settings: Settings = request.app.state.settings
    response.set_cookie(
        customers.COOKIE, token, max_age=int(customers.SESSION_LIFETIME.total_seconds()), httponly=True,
        secure=settings.base_url.startswith("https://"), samesite="lax", path="/",
    )  # fmt: skip


def _html(text: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(text, status_code=status, headers={"Cache-Control": "no-store"})


@router.get("/customer/sign-in", response_class=HTMLResponse, summary="The customer sign-in page")
def sign_in_page(
    request: Request, conn: Db, next: Annotated[str, Query(max_length=500)] = ""
) -> HTMLResponse:
    account = _account(conn, request)
    return _html(pages.sign_in(_brand(conn, account), action=SIGN_IN, next_path=customers.safe_next(next)))


@router.post("/customer/sign-in", summary="Sign a customer in, or email them a link")
def sign_in(
    request: Request,
    conn: Db,
    email: Annotated[str, Form(max_length=320)],
    password: Annotated[str, Form(max_length=200)] = "",
    next: Annotated[str, Form(max_length=500)] = "",
) -> Response:
    account = _account(conn, request)
    brand = _brand(conn, account)
    next_path = customers.safe_next(next)
    throttle = request.app.state.login_throttle
    keys = (f"customer:{account['id']}:{email.strip().lower()}", f"ip:{client_ip(request)}")
    if throttle.blocked(*keys):
        page = pages.sign_in(brand, action=SIGN_IN, next_path=next_path, email=email,
                             error="Too many attempts. Wait 15 minutes and try again.")  # fmt: skip
        return _html(page, 429)
    if password:
        who = customers.authenticate(conn, account["id"], email, password)
        if who is None:
            throttle.failed(*keys)
            wrong = "Wrong email or password. Leave the password blank to get a link by email."
            page = pages.sign_in(brand, action=SIGN_IN, next_path=next_path, email=email, error=wrong)
            return _html(page, 401)
        throttle.succeeded(keys[0])
        with transaction(conn):
            token = customers.start_session(conn, who.id, request.headers.get("user-agent", ""))
        response = RedirectResponse(next_path or "/", status_code=303)
        _set_cookie(response, request, token)
        return response
    try:
        with transaction(conn):
            token = customers.new_link(conn, account["id"], email, next_path=next_path)
    except customers.CustomerProblem as exc:
        return _html(
            pages.sign_in(brand, action=SIGN_IN, next_path=next_path, email=email, error=str(exc)), 422
        )
    throttle.failed(f"ip:{client_ip(request)}")  # links count against the address, so it can't flood inboxes
    settings: Settings = request.app.state.settings
    mailer: SafeMailer = request.app.state.mailer
    link = f"{account_url(settings, account)}/_hub/customer/link/{token}"
    email_out = messages.customer_link(to=email.strip(), account=brand.business, link=link)
    mailer.deliver(emailbrand.branded(conn, account["id"], email_out, brand.business))
    return _html(pages.sign_in(brand, action=SIGN_IN, email=email, sent=True))


@router.get("/customer/link/{token}", summary="A customer's sign-in link")
def use_link(token: Annotated[str, Path(max_length=100)], request: Request, conn: Db) -> Response:
    account = _account(conn, request)
    try:
        with transaction(conn):
            who, next_path = customers.use_link(conn, account["id"], token)
            session = customers.start_session(conn, who.id, request.headers.get("user-agent", ""))
    except customers.CustomerProblem as exc:
        return _html(pages.message(_brand(conn, account), "That link doesn't work", str(exc)), 410)
    response = RedirectResponse(next_path or "/", status_code=303)
    _set_cookie(response, request, session)
    return response


@router.post("/customer/sign-out", summary="Sign the customer out")
def sign_out(request: Request, conn: Db, next: Annotated[str, Form(max_length=500)] = "") -> Response:
    token = request.cookies.get(customers.COOKIE, "")
    if token:
        with transaction(conn):
            customers.end_session(conn, token)
    response = RedirectResponse(customers.safe_next(next) or SIGN_IN, status_code=303)
    response.delete_cookie(customers.COOKIE, path="/")
    return response


@router.get("/customer/me", summary="The signed-in customer, for the account's pages")
def me(request: Request, conn: Db) -> dict[str, Any]:
    account = _account(conn, request)
    session = customers.load_session(conn, request.cookies.get(customers.COOKIE, ""), account["id"])
    if session is None:
        raise ProblemError(401, "customer-sign-in", "Please sign in", None)
    c = session.customer
    return {"id": c.id, "email": c.email, "name": c.name, "csrf_token": session.csrf_token}


# ------------------------------------------------------------------------------ joining a hub


@router.post("/customers/import/{slug}", summary="Bring an app's own customers into the account's sign-in")
def import_from_app(
    slug: Annotated[str, Path(pattern=r"^[a-z][a-z0-9-]{1,30}$")],
    request: Request,
    conn: Db,
    owner: Owner,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Merged by email, keeping passwords; `dry_run` is the summary to show the owner first."""
    settings: Settings = request.app.state.settings
    app = apps.app_by_slug(conn, owner.account_id, slug)
    if app is None:
        raise ProblemError(404, "not-found", "That app isn't here", None)
    account = conn.execute("SELECT * FROM accounts WHERE id = ?", (owner.account_id,)).fetchone()
    install = conn.execute("SELECT install_id FROM install").fetchone()["install_id"]
    token = jws.sign(ensure_signing_key(settings), {"iss": install, "aud": slug, "sub": "studiohub"})
    transport = getattr(request.app.state, "app_transport", None) or dashboard.quick_http
    url = f"{app['upstream'].rstrip('/')}/_studio/accounts/{quote(account['username'])}/customers/export"
    status, reply = transport(
        "GET", url, {"Authorization": f"Bearer {token}", "Accept": "application/json"}, None
    )
    if not 200 <= status < 300:
        raise ProblemError(502, "app-unreachable", f"{app['name']} didn't give its customers", None)
    try:
        exported = json.loads(reply)
        with transaction(conn):
            summary = customers.import_customers(conn, owner.account_id, exported, dry_run=dry_run)
            if not dry_run:
                audit.note(conn, request, owner, "people", "customers.imported",
                           f"Brought {summary['added']} new customers in from {app['name']}"
                           f" ({summary['merged']} were already here)", in_transaction=True)  # fmt: skip
    except (ValueError, customers.CustomerProblem) as exc:
        raise ProblemError(
            422, "bad-export", f"{app['name']}'s customers couldn't be read", str(exc)
        ) from exc
    return {k: v for k, v in summary.items() if k != "ids"} | ({"ids": summary["ids"]} if not dry_run else {})
