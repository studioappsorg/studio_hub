"""/_hub/server/settings: the server's own settings after setup (design §9), owners on a
self-hosted server only. Kept in `_hub/settings.env` with the domain, so they're in the
server's backups. A setting the server's environment sets wins, and shows as "set on the server".
Saving restarts the hub (a few seconds) so every part of it uses the new values."""

from __future__ import annotations

import dataclasses
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request
from pydantic import EmailStr, Field

from .. import audit
from ..config import SET_ON_SERVER, Settings, save_settings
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


def _view(settings: Settings) -> dict[str, Any]:
    on_server = sorted(SET_ON_SERVER)
    return {
        "mail": {
            "host": settings.smtp_host,
            "port": settings.smtp_port,
            "security": settings.smtp_security,
            "username": settings.smtp_username,
            "password_set": bool(settings.smtp_password),
            "mail_from": settings.mail_from,
            "relay_host": settings.relay_host,
        },
        "backups": {
            "every_hours": settings.backup_every_hours,
            "keep": settings.backup_keep,
            "command": settings.backup_command,
        },
        "set_on_server": [k.removeprefix("STUDIOHUB_").lower() for k in on_server],
        "address": settings.base_url,
    }


@router.get("/settings", summary="The server's mail and backup settings")
def get_settings(request: Request, owner: Owner) -> dict[str, Any]:
    return _view(_self_hosted(request))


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
    send_test_to: EmailStr


@router.put("/settings/mail", summary="Change the server's mail and send a test")
def put_mail(body: MailSettings, request: Request, conn: Db, owner: Owner) -> dict[str, Any]:
    """The test is sent first; nothing is saved unless it goes."""
    settings = _self_hosted(request)
    _refuse_server_set(["STUDIOHUB_SMTP_HOST", "STUDIOHUB_SMTP_PASSWORD", "STUDIOHUB_MAIL_FROM"])
    password = settings.smtp_password if body.password is None else body.password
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
    save_settings(settings.settings_file, {
        "STUDIOHUB_SMTP_HOST": body.host, "STUDIOHUB_SMTP_PORT": str(body.port),
        "STUDIOHUB_SMTP_SECURITY": body.security, "STUDIOHUB_SMTP_USERNAME": body.username,
        "STUDIOHUB_SMTP_PASSWORD": password, "STUDIOHUB_MAIL_FROM": body.mail_from,
    })  # fmt: skip
    audit.note(conn, request, owner, "settings", "server.mail", f"Set the server's mail to {body.host}",
               details={"host": body.host, "from": body.mail_from})  # fmt: skip
    return {"saved": True, "restarting": restart_soon(settings)}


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
    folder = Path(tempfile.mkdtemp(prefix="studiohub-offsite-test-"))
    try:
        (folder / "studiohub-test.txt").write_text("StudioHub off-site backup test. Safe to delete.\n")
        command = body.command.replace("{path}", shlex.quote(str(folder))).replace(
            "{account}", shlex.quote("_test")
        )
        try:
            result = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=300)
        except subprocess.TimeoutExpired:
            return {"ok": False, "output": "It didn't finish within 5 minutes."}
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    output = (result.stdout + result.stderr)[-2000:]
    worked = "it worked" if result.returncode == 0 else "it failed"
    audit.note(conn, request, owner, "backups", "server.backups_test", f"Tested the off-site copy: {worked}")
    return {"ok": result.returncode == 0, "output": output}
