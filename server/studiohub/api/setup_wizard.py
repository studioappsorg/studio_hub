"""/_hub/setup/…: the first-run wizard on a fresh self-hosted server.

1. The setup code from the server (when the bootstrap script asked for one).
2. The domain: the hub shows the DNS record to add, checks it, then points its site in the
   server's shared Caddy at it (Caddy gets the certificate by itself) and moves there.
3. The owner account (POST /_hub/setup).
4. Email settings, tested by sending a real email, then saved.
5. Apps, from Account > Apps.
"""

from __future__ import annotations

import dataclasses
import os
import re
import socket
import threading
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Request, Response
from pydantic import EmailStr, Field

from .. import audit, install
from ..config import Settings, save_settings
from ..deps import Db, Owner
from ..docker import EngineDocker
from ..edge import EdgeRefused
from ..errors import ProblemError
from ..mailer import Email, SmtpMailer
from ..runner import routes_config, site_writer
from ..schemas import Strict

router = APIRouter(prefix="/setup", tags=["Setup"])
_HOSTNAME = re.compile(r"^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")

Resolver = Callable[[str], set[str]]


def resolve(domain: str) -> set[str]:
    try:
        return {str(info[4][0]) for info in socket.getaddrinfo(domain, None)}
    except OSError:
        return set()


def _before_setup(request: Request, conn: Db, token: str) -> Settings:
    settings: Settings = request.app.state.settings
    if settings.hosted or conn.execute("SELECT 1 FROM accounts").fetchone():
        raise ProblemError(404, "not-found", "Setup is finished", None)
    if not install.setup_token_ok(conn, token):
        raise ProblemError(
            403, "bad-setup-token", "That setup code isn't right", "It's printed on the server."
        )
    return settings


def restart_soon(settings: Settings) -> bool:
    """Saved settings take effect when the hub starts again. In its container (the bootstrap
    sets STUDIOHUB_SELF_RESTART=1) it just exits and Docker starts it again."""
    if os.environ.get("STUDIOHUB_SELF_RESTART") != "1":
        return False
    threading.Timer(1.5, lambda: os._exit(0)).start()
    return True


@router.get("/state", summary="What the setup wizard needs to know")
def state(request: Request, conn: Db) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    return {
        "token_required": install.setup_token_required(conn),
        "address": settings.base_url,
        "public_ip": settings.public_ip,
        "caddy_managed": bool(settings.edge_sites_dir),
        "email_configured": bool(settings.smtp_host),
    }


class Token(Strict):
    token: Annotated[str, Field(max_length=100)] = ""


@router.post("/token", status_code=204, summary="Check the setup code")
def check_token(body: Token, request: Request, conn: Db) -> Response:
    _before_setup(request, conn, body.token)
    return Response(status_code=204)


class Domain(Strict):
    token: Annotated[str, Field(max_length=100)] = ""
    domain: Annotated[str, Field(min_length=4, max_length=253)]


def _domain(value: str) -> str:
    domain = value.strip().lower().removeprefix("https://").removeprefix("http://").strip("/")
    if not _HOSTNAME.match(domain):
        raise ProblemError(
            422, "bad-domain", "That isn't a domain name", "For example: studio.yourbusiness.com"
        )
    return domain


@router.post("/dns", summary="Does the domain point at this server yet?")
def check_dns(body: Domain, request: Request, conn: Db) -> dict[str, Any]:
    settings = _before_setup(request, conn, body.token)
    domain = _domain(body.domain)
    resolver: Resolver = getattr(request.app.state, "resolver", resolve)
    found = sorted(resolver(domain))
    expected = settings.public_ip
    return {
        "domain": domain,
        "expected": expected,
        "found": found,
        "ok": bool(found) and (not expected or expected in found),
        "record": {"type": "A", "name": domain, "value": expected or "this server's IP address"},
    }


@router.post("/domain", summary="Use this domain from now on")
def use_domain(body: Domain, request: Request, conn: Db) -> dict[str, Any]:
    """Points the hub's site in the shared Caddy at the address (Caddy fetches the certificate
    itself), saves it, and restarts the hub so links in emails use it. The wizard carries on at
    the new address. If Caddy refuses, nothing changes."""
    settings = _before_setup(request, conn, body.token)
    domain = _domain(body.domain)
    resolver: Resolver = getattr(request.app.state, "resolver", resolve)
    if not resolver(domain):
        raise ProblemError(
            409, "dns-not-ready", "The domain doesn't point anywhere yet", "Add the DNS record first."
        )
    if settings.edge_sites_dir:
        write = getattr(request.app.state, "site_writer", None) or site_writer(
            settings, EngineDocker(settings.docker_socket)
        )
        assert write is not None
        try:
            write(routes_config(dataclasses.replace(settings, caddy_site=domain), conn))
        except EdgeRefused as exc:
            raise ProblemError(
                502, "edge-refused", "The server's Caddy refused that address", str(exc)
            ) from exc
    save_settings(
        settings.settings_file, {"STUDIOHUB_BASE_URL": f"https://{domain}", "STUDIOHUB_CADDY_SITE": domain}
    )
    return {"next_url": f"https://{domain}/", "restarting": restart_soon(settings)}


class EmailSettings(Strict):
    host: Annotated[str, Field(min_length=1, max_length=253)]
    port: Annotated[int, Field(ge=1, le=65535)] = 587
    security: Annotated[str, Field(pattern=r"^(starttls|tls|none)$")] = "starttls"
    username: Annotated[str, Field(max_length=200)] = ""
    password: Annotated[str, Field(max_length=500)] = ""
    mail_from: Annotated[str, Field(min_length=3, max_length=200)]
    send_test_to: EmailStr


@router.post("/email", summary="Set the mail server for invites and password resets")
def email_settings(body: EmailSettings, request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    """Sends a test email with these settings first; they're saved only if it goes."""
    settings: Settings = request.app.state.settings
    trial = dataclasses.replace(
        settings, smtp_host=body.host, smtp_port=body.port, smtp_security=body.security,
        smtp_username=body.username, smtp_password=body.password, mail_from=body.mail_from,
    )  # fmt: skip
    sender = getattr(request.app.state, "smtp_factory", SmtpMailer)(trial)
    try:
        sender.send(Email(to=str(body.send_test_to), subject="StudioHub can send email",
                          text="This test email shows StudioHub's mail settings work.\n"))  # fmt: skip
    except Exception as exc:
        raise ProblemError(422, "email-failed", "That didn't work", f"{type(exc).__name__}: {exc}") from exc
    save_settings(settings.settings_file, {
        "STUDIOHUB_SMTP_HOST": body.host, "STUDIOHUB_SMTP_PORT": str(body.port),
        "STUDIOHUB_SMTP_SECURITY": body.security, "STUDIOHUB_SMTP_USERNAME": body.username,
        "STUDIOHUB_SMTP_PASSWORD": body.password, "STUDIOHUB_MAIL_FROM": body.mail_from,
    })  # fmt: skip
    audit.note(
        conn,
        request,
        owner,
        "settings",
        "email.changed",
        f"Set the mail server to {body.host}",
        details={"host": body.host, "port": body.port, "from": body.mail_from},
    )
    return {"saved": True, "restarting": restart_soon(settings)}
