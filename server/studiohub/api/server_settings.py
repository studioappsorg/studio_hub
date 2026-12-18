"""/_hub/server/settings and /_hub/server/domain: the server's own settings after setup
(design §9), owners on a self-hosted server only. The domain change is in domain.py.
Settings are kept in `_hub/settings.env` with the domain, so they're in the server's backups.
A setting the server's environment sets wins, and shows as "set on the server".
Saving restarts the hub (a few seconds) so every part of it uses the new values."""

from __future__ import annotations

import dataclasses
import shutil
import sqlite3
import subprocess
import tempfile
from email.utils import formataddr, parseaddr
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request
from fastapi.responses import Response
from pydantic import EmailStr, Field

from .. import audit, business, offsite, sealed
from .. import domain as domains
from ..backups import offsite_command
from ..config import SET_ON_SERVER, Settings, save_settings
from ..db import transaction
from ..deps import Db, Owner
from ..errors import ProblemError
from ..mailer import Email, SmtpMailer
from ..schemas import Strict
from .setup_wizard import restart_soon

router = APIRouter(prefix="/server", tags=["Server"])


def _self_hosted(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    if settings.hosted:
        raise ProblemError(404, "not-found", "Not found", None)
    return settings


def _mail(settings: Settings, conn: sqlite3.Connection, account_id: str) -> dict[str, Any]:
    """The one mail server. Before 0.9 the apps could be given a different one: `apps_use` names it
    until the owner saves here, which puts everything on this one."""
    sending = business.section(conn, account_id, "sending")
    own = conn.execute(
        "SELECT 1 FROM account_apps WHERE account_id = ? AND own_sending = 1", (account_id,)
    ).fetchone()
    theirs = sending.smtp.host if sending.method == "smtp" else sending.method
    name, address = parseaddr(settings.mail_from)
    view = {
        "host": settings.smtp_host,
        "port": settings.smtp_port,
        "security": settings.smtp_security,
        "username": settings.smtp_username,
        "password_set": bool(settings.smtp_password),
        "from_name": name,
        "from_email": address,
    }
    if not settings.smtp_host and sending.method == "smtp" and sending.ready:
        view |= {
            "host": sending.smtp.host,
            "port": sending.smtp.port,
            "security": sending.smtp.security,
            "username": sending.smtp.username,
            "password_set": bool(sending.smtp.password),
            "from_name": sending.from_name,
            "from_email": str(sending.from_email or ""),
        }
    same = not sending.ready or (
        theirs == settings.smtp_host
        and sending.smtp.username == settings.smtp_username
        and str(sending.from_email or "") == address
    )
    return {
        **view,
        "reply_to": str(sending.reply_to or ""),
        "relay_host": settings.relay_host,
        "apps_use": None if same and not own else theirs or "their own settings",
    }


def _view(settings: Settings, conn: sqlite3.Connection, account_id: str) -> dict[str, Any]:
    on_server = sorted(SET_ON_SERVER)
    bulk = business.bulk(conn, account_id)
    server = bulk["smtp"]
    return {
        "mail": _mail(settings, conn, account_id),
        "bulk": {
            **bulk,
            "smtp": server and {k: v for k, v in server.items() if k != "password"},
            "password_set": bool(server and server["password"]),
        },
        "backups": {
            "every_hours": settings.backup_every_hours,
            "keep": settings.backup_keep,
            "command": settings.backup_command,
        },
        "offsite": offsite.view(settings),
        "recovery": sealed.recovery(settings),
        "rclone": offsite.rclone() is not None,
        "set_on_server": [k.removeprefix("STUDIOHUB_").lower() for k in on_server],
        "address": settings.base_url,
    }


@router.get("/settings", summary="The server's mail and backup settings")
def get_settings(request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    return _view(_self_hosted(request), conn, owner.account_id)


def _refuse_server_set(keys: list[str]) -> None:
    held = [k for k in keys if k in SET_ON_SERVER]
    if held:
        names = ", ".join(k.removeprefix("STUDIOHUB_").lower() for k in held)
        raise ProblemError(
            409, "set-on-server", "That's set on the server",
            f"{names} comes from the server's own settings. Change it there,"
            " or remove it there to change it here.",
        )  # fmt: skip


class MailSettings(Strict):
    host: Annotated[str, Field(min_length=1, max_length=253)]
    port: Annotated[int, Field(ge=1, le=65535)] = 587
    security: Literal["starttls", "tls", "none"] = "starttls"
    username: Annotated[str, Field(max_length=200)] = ""
    password: Annotated[str | None, Field(max_length=500)] = None
    """Leave out to keep the saved one."""
    mail_from: Annotated[str, Field(min_length=3, max_length=200)]
    reply_to: EmailStr | Literal[""] | None = None
    """Where replies to the apps' email go. Leave out to keep it as it is."""
    send_test_to: EmailStr


@router.put("/settings/mail", summary="Set the mail server for everything, and send a test")
def put_mail(body: MailSettings, request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    """StudioHub's own email and every app's. The test is sent first; nothing is saved unless it
    goes."""
    settings = _self_hosted(request)
    _refuse_server_set(
        [k for k, v in (("STUDIOHUB_SMTP_HOST", body.host != settings.smtp_host),
                        ("STUDIOHUB_SMTP_PORT", body.port != settings.smtp_port),
                        ("STUDIOHUB_SMTP_SECURITY", body.security != settings.smtp_security),
                        ("STUDIOHUB_SMTP_USERNAME", body.username != settings.smtp_username),
                        ("STUDIOHUB_SMTP_PASSWORD", body.password is not None),
                        ("STUDIOHUB_MAIL_FROM", parseaddr(body.mail_from) != parseaddr(settings.mail_from)))
         if v]
    )  # fmt: skip
    password = body.password
    if password is None:
        password = settings.smtp_password
        sending = business.section(conn, owner.account_id, "sending")
        if not settings.smtp_host and sending.smtp.host == body.host:
            password = sending.smtp.password  # the form started from the apps' mail server
    trial = dataclasses.replace(
        settings, smtp_host=body.host, smtp_port=body.port, smtp_security=body.security,
        smtp_username=body.username, smtp_password=password, mail_from=body.mail_from,
    )  # fmt: skip
    sender = getattr(request.app.state, "smtp_factory", SmtpMailer)(trial)
    try:
        sender.send(Email(to=str(body.send_test_to), subject="StudioHub can send email",
                          text="This test shows the server's mail settings work.\n"))  # fmt: skip
    except Exception as exc:
        raise ProblemError(
            422, "email-failed", "The test didn't send", f"{type(exc).__name__}: {exc}"
        ) from exc
    smtp = {"host": body.host, "port": body.port, "security": body.security,
            "username": body.username, "password": password}  # fmt: skip
    reply_to = None if body.reply_to is None else str(body.reply_to)
    try:
        with transaction(conn):
            business.use_mail_server(conn, owner.account_id, smtp, body.mail_from, reply_to, owner.user_id)
    except business.SettingsError as exc:
        raise ProblemError(422, "validation", str(exc), "; ".join(exc.fields.values()) or None) from exc
    save_settings(settings.settings_file, {
        "STUDIOHUB_SMTP_HOST": body.host, "STUDIOHUB_SMTP_PORT": str(body.port),
        "STUDIOHUB_SMTP_SECURITY": body.security, "STUDIOHUB_SMTP_USERNAME": body.username,
        "STUDIOHUB_SMTP_PASSWORD": password, "STUDIOHUB_MAIL_FROM": body.mail_from,
    })  # fmt: skip
    audit.note(conn, request, owner, "settings", "server.mail", f"Set the mail server to {body.host}",
               details={"host": body.host, "from": body.mail_from})  # fmt: skip
    return {"saved": True, "restarting": restart_soon(settings)}


class BulkServer(Strict):
    host: Annotated[str, Field(min_length=1, max_length=253)]
    port: Annotated[int, Field(ge=1, le=65535)] = 587
    security: Literal["starttls", "tls", "none"] = "starttls"
    username: Annotated[str, Field(max_length=200)] = ""
    password: Annotated[str | None, Field(max_length=500)] = None
    """Leave out to keep the saved one."""


class BulkSettings(Strict):
    from_name: Annotated[str, Field(max_length=200)] = ""
    from_email: EmailStr | Literal[""] = ""
    """Empty: the same as other email."""
    smtp: BulkServer | None = None
    """None: the same mail server as other email."""
    send_test_to: EmailStr


@router.put("/settings/bulk", summary="Set how Campaign's mail-outs are sent, and send a test")
def put_bulk(body: BulkSettings, request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    """Their own from address, their own mail server, both, or neither. The test is sent first;
    nothing is saved unless it goes."""
    settings = _self_hosted(request)
    smtp: dict[str, Any] | None = None
    if body.smtp:
        smtp = body.smtp.model_dump()
        if smtp["password"] is None:
            smtp["password"] = (business.bulk(conn, owner.account_id)["smtp"] or {}).get("password", "")
    if not settings.smtp_host and not (smtp and body.from_email):
        raise ProblemError(
            409, "not-set-up", "Set up Email first", "Mail-outs use its mail server and address."
        )
    name, address = parseaddr(settings.mail_from)
    sender_name = body.from_name.strip() or name
    trial = dataclasses.replace(
        settings, mail_from=formataddr((sender_name, str(body.from_email) or address))
    )
    if smtp:
        trial = dataclasses.replace(trial, **{f"smtp_{k}": v for k, v in smtp.items()})
    try:
        getattr(request.app.state, "smtp_factory", SmtpMailer)(trial).send(
            Email(to=str(body.send_test_to), subject="StudioHub can send bulk email",
                  text="This test shows the settings for Campaign's mail-outs work.\n"))  # fmt: skip
    except Exception as exc:
        raise ProblemError(
            422, "email-failed", "The test didn't send", f"{type(exc).__name__}: {exc}"
        ) from exc
    with transaction(conn):
        value = {"from_name": body.from_name.strip(), "from_email": str(body.from_email), "smtp": smtp}
        business.save_bulk(conn, owner.account_id, value, owner.user_id)
        where = smtp["host"] if smtp else "the usual mail server"
        audit.note(conn, request, owner, "settings", "server.bulk", f"Set bulk email to go through {where}",
                   details={"from": str(body.from_email)}, in_transaction=True)  # fmt: skip
    return {"saved": True}


class BackupSettings(Strict):
    every_hours: Annotated[int, Field(ge=0, le=24 * 7)] = 24
    """0 turns scheduled backups off."""
    keep: Annotated[int, Field(ge=1, le=365)] = 14
    command: Annotated[str, Field(max_length=500)] = ""
    """Copies each backup off the server: {path} is the backup's folder, {account} whose it is."""


@router.put("/settings/backups", summary="How often to back up, how many to keep, where to copy them")
def put_backups(body: BackupSettings, request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    settings = _self_hosted(request)
    _refuse_server_set(
        [k for k, v in (("STUDIOHUB_BACKUP_EVERY_HOURS", body.every_hours != settings.backup_every_hours),
                        ("STUDIOHUB_BACKUP_KEEP", body.keep != settings.backup_keep),
                        ("STUDIOHUB_BACKUP_COMMAND", body.command != settings.backup_command)) if v]
    )  # fmt: skip
    save_settings(settings.settings_file, {
        "STUDIOHUB_BACKUP_EVERY_HOURS": str(body.every_hours), "STUDIOHUB_BACKUP_KEEP": str(body.keep),
        "STUDIOHUB_BACKUP_COMMAND": body.command,
    })  # fmt: skip
    summary = (
        f"Backups every {body.every_hours} hours, keeping {body.keep}" if body.every_hours else
        "Turned scheduled backups off"
    ) + (", copied off the server" if body.command else "")  # fmt: skip
    audit.note(conn, request, owner, "backups", "server.backups", summary)
    return {"saved": True, "restarting": restart_soon(settings)}


class OffsiteTest(Strict):
    command: Annotated[str, Field(min_length=1, max_length=500)]


@router.post("/settings/backups/test", summary="Try the off-site copy with a small test folder")
def test_offsite(body: OffsiteTest, request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    """Runs the command once on a folder holding one small file, so you know it works before
    the first real backup depends on it."""
    _self_hosted(request)
    ok, output = _try_copy(body.command)
    worked = "it worked" if ok else "it failed"
    audit.note(conn, request, owner, "backups", "server.backups_test", f"Tested the off-site copy: {worked}")
    return {"ok": ok, "output": output}


def _try_copy(template: str) -> tuple[bool, str]:
    """Run an off-site command once on a folder holding one small file."""
    parent = Path(tempfile.mkdtemp(prefix="studiohub-offsite-test-"))
    folder = parent / "studiohub-test"
    try:
        folder.mkdir()
        (folder / "studiohub-test.txt").write_text("StudioHub off-site backup test. Safe to delete.\n")
        command = offsite_command(template, folder, "_test")
        try:
            result = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=300)
        except subprocess.TimeoutExpired:
            return False, "It didn't finish within 5 minutes."
    finally:
        shutil.rmtree(parent, ignore_errors=True)
    return result.returncode == 0, (result.stdout + result.stderr)[-2000:]


class OffsiteTarget(Strict):
    """Leave a secret out to keep the saved one (when the kind is the same)."""

    kind: Literal["s3", "b2", "sftp"]
    bucket: Annotated[str, Field(max_length=200)] = ""
    prefix: Annotated[str, Field(max_length=200)] = ""
    endpoint: Annotated[str, Field(max_length=300)] = ""
    region: Annotated[str, Field(max_length=60)] = ""
    access_key_id: Annotated[str, Field(max_length=200)] = ""
    secret_access_key: Annotated[str | None, Field(max_length=500)] = None
    key_id: Annotated[str, Field(max_length=200)] = ""
    application_key: Annotated[str | None, Field(max_length=500)] = None
    host: Annotated[str, Field(max_length=253)] = ""
    port: Annotated[int, Field(ge=1, le=65535)] = 22
    username: Annotated[str, Field(max_length=100)] = ""
    password: Annotated[str | None, Field(max_length=500)] = None
    private_key: Annotated[str | None, Field(max_length=20000)] = None
    path: Annotated[str, Field(max_length=300)] = ""


@router.put("/settings/offsite", summary="Copy backups to S3-compatible storage, Backblaze B2 or SFTP")
def put_offsite(body: OffsiteTarget, request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    """A small test folder is copied there first; nothing is saved unless that works."""
    settings = _self_hosted(request)
    _refuse_server_set(["STUDIOHUB_BACKUP_COMMAND"])
    target = offsite.merged(settings, body.model_dump())
    trial = Path(tempfile.mkdtemp(prefix="studiohub-offsite-"))
    try:
        try:
            command, _ = offsite.prepare(settings, target, trial)
        except offsite.OffsiteError as exc:
            raise ProblemError(422, "offsite-incomplete", "That can't be used yet", str(exc)) from exc
        ok, output = _try_copy(command)
    finally:
        shutil.rmtree(trial, ignore_errors=True)
    if not ok:
        raise ProblemError(422, "offsite-failed", "The test copy didn't work", output or None)
    save_settings(settings.settings_file, {"STUDIOHUB_BACKUP_COMMAND": offsite.save(settings, target)})
    audit.note(conn, request, owner, "backups", "server.offsite",
               f"Backups are copied to {offsite.describe(target)}")  # fmt: skip
    return {"saved": True, "offsite": offsite.view(settings), "restarting": restart_soon(settings)}


@router.delete("/settings/offsite", summary="Stop copying backups off the server")
def delete_offsite(request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    settings = _self_hosted(request)
    _refuse_server_set(["STUDIOHUB_BACKUP_COMMAND"])
    offsite.forget(settings)
    save_settings(settings.settings_file, {"STUDIOHUB_BACKUP_COMMAND": ""})
    audit.note(
        conn, request, owner, "backups", "server.offsite", "Backups are no longer copied off the server"
    )
    return {"saved": True, "restarting": restart_soon(settings)}


# ---------------------------------------------------------------------------------- recovery key


@router.get("/recovery-key", summary="Download the recovery key for off-site copies (until it's kept)")
def recovery_key(request: Request, conn: Db, owner: Owner) -> Response:
    settings = _self_hosted(request)
    text = sealed.recovery_text(settings)
    if text is None:
        raise ProblemError(
            410, "kept", "Already kept", "The server no longer has it. Make a new one if it's been lost."
        )
    audit.note(conn, request, owner, "backups", "server.recovery_key", "The recovery key was downloaded")
    return Response(
        text,
        media_type="text/plain",
        headers={
            "Content-Disposition": 'attachment; filename="studiohub-recovery-key.txt"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/recovery-key/kept", summary="I've kept the recovery key: the server forgets it")
def recovery_kept(request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    settings = _self_hosted(request)
    sealed.recovery_kept(settings)
    audit.note(
        conn,
        request,
        owner,
        "backups",
        "server.recovery_key",
        "The recovery key is kept; the server forgot it",
    )
    return {"recovery": sealed.recovery(settings)}


@router.post("/recovery-key/new", summary="Make a new recovery key (for copies from now on)")
def recovery_new(request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    settings = _self_hosted(request)
    sealed.recovery_replace(settings)
    audit.note(conn, request, owner, "backups", "server.recovery_key", "A new recovery key was made")
    return {"recovery": sealed.recovery(settings)}


# ---------------------------------------------------------------------------------- domain


def _domain_tools(request: Request, settings: Settings) -> dict[str, Any]:
    from ..docker import EngineDocker
    from ..runner import http_get, site_writer

    state = request.app.state
    write = getattr(state, "site_writer", None)
    if write is None and settings.edge_sites_dir:
        write = site_writer(settings, EngineDocker(settings.docker_socket))
    return {
        "resolver": getattr(state, "resolver", domains.resolve),
        "write": write,
        "get": getattr(state, "http_get", http_get),
        **getattr(state, "domain_timing", {}),
    }


@router.get("/domain", summary="The hub's domain, and the one before it while it still redirects")
def get_domain(request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    return domains.view(_self_hosted(request), conn)


class DomainName(Strict):
    domain: Annotated[str, Field(min_length=4, max_length=253)]


@router.post("/domain/check", summary="Does a domain point at this server yet?")
def check_domain(body: DomainName, request: Request, owner: Owner) -> dict[str, Any]:
    settings = _self_hosted(request)
    resolver = getattr(request.app.state, "resolver", domains.resolve)
    return domains.dns(settings, resolver, domains.normalise(body.domain))


class DomainChange(Strict):
    domain: Annotated[str, Field(min_length=4, max_length=253)]
    confirm: Annotated[str, Field(max_length=253)]
    """The new domain typed again: a dangerous change is confirmed by typing its name."""


def _move(request: Request, conn: Db, owner: Owner, domain: str, undo: bool) -> dict[str, Any]:
    settings = _self_hosted(request)
    result = domains.change(settings, conn, domain, by=owner.user_id, **_domain_tools(request, settings))
    old = result["previous"] or settings.base_url
    summary = (
        f"Put the domain back to {domain} (it was {old})"
        if undo
        else f"Moved StudioHub from {old} to {domain}"
    )
    audit.note(conn, request, owner, "settings", "server.domain_undone" if undo else "server.domain",
               summary, details={"domain": domain, "previous": result["previous"]})  # fmt: skip
    return {**result, "restarting": restart_soon(settings)}


@router.put("/domain", summary="Move StudioHub and its apps to a new domain")
def put_domain(body: DomainChange, request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    """Checks the DNS and the certificate first; if either isn't ready, nothing changes. The old
    domain then redirects for 30 days, and the change can be undone in that time."""
    domain = domains.normalise(body.domain)
    if body.confirm.strip().lower() != domain:
        raise ProblemError(422, "not-confirmed", "Type the new domain to confirm", None)
    return _move(request, conn, owner, domain, undo=False)


class DomainUndo(Strict):
    confirm: Annotated[str, Field(max_length=253)]
    """The previous domain typed again."""


@router.post("/domain/undo", summary="Go back to the previous domain (within 30 days)")
def undo_domain(body: DomainUndo, request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    _self_hosted(request)
    earlier = domains.previous(conn)
    if earlier is None:
        raise ProblemError(
            409, "nothing-to-undo", "There's no domain change to undo",
            f"A change can be undone for {domains.REDIRECT_DAYS} days.",
        )  # fmt: skip
    if body.confirm.strip().lower() != earlier[0]:
        raise ProblemError(422, "not-confirmed", "Type the previous domain to confirm", None)
    return _move(request, conn, owner, earlier[0], undo=True)
