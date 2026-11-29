"""Request plumbing shared by every endpoint: the database connection and who is signed in."""

from __future__ import annotations

import hmac
import sqlite3
from collections.abc import Iterator
from typing import Annotated

from fastapi import Cookie, Depends, Header, Request

from .accounts import SESSION_COOKIE, Session, load_session
from .config import Settings
from .db import connect
from .errors import ProblemError
from .tenancy import current_account


def get_db(request: Request) -> Iterator[sqlite3.Connection]:
    settings: Settings = request.app.state.settings
    conn = connect(settings.database_path)
    try:
        yield conn
    finally:
        conn.close()


Db = Annotated[sqlite3.Connection, Depends(get_db)]
SessionCookie = Annotated[str | None, Cookie(alias=SESSION_COOKIE)]

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def signed_in(
    request: Request, conn: sqlite3.Connection, token: str | None, csrf: str | None
) -> Session | None:
    """The signed-in person for this account, or None. Changes must also carry the
    session's CSRF token, so other websites can't act on someone's behalf."""
    if not token:
        return None
    session = load_session(conn, token)
    if session is None:
        return None
    account = current_account(conn, request)
    if account is None or account["id"] != session.account_id:
        return None  # a session for another account's address
    if request.method not in _SAFE_METHODS and not (csrf and hmac.compare_digest(csrf, session.csrf_token)):
        raise ProblemError(403, "csrf", "Missing security token", "Reload the page and try again.")
    return session


def require_person(
    request: Request,
    conn: Db,
    studio_session: SessionCookie = None,
    x_csrf_token: Annotated[str | None, Header()] = None,
) -> Session:
    session = signed_in(request, conn, studio_session, x_csrf_token)
    if session is None:
        raise ProblemError(401, "unauthorized", "Please sign in", None)
    return session


def require_admin(person: Annotated[Session, Depends(require_person)]) -> Session:
    if person.role not in ("owner", "admin"):
        raise ProblemError(403, "forbidden", "Only owners and admins can do that", None)
    return person


def require_owner(person: Annotated[Session, Depends(require_person)]) -> Session:
    if person.role != "owner":
        raise ProblemError(403, "forbidden", "Only the account owner can do that", None)
    return person


Person = Annotated[Session, Depends(require_person)]
Admin = Annotated[Session, Depends(require_admin)]
Owner = Annotated[Session, Depends(require_owner)]


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "-"
