"""Where backups are copied off the server (design §9, Settings > Off-site copy): an S3-compatible bucket,
Backblaze B2, or a server reached by SFTP, filled in as a form instead of a command.

The hub's image carries rclone. A target is kept in `_hub/offsite.json` (readable by the hub
alone, and in the server's backups) and written out as rclone's own config, `_hub/offsite.conf`;
the backup command then becomes `rclone --config … copy {path} offsite:<where>/{account}/{name}`.
A command typed by hand (STUDIOHUB_BACKUP_COMMAND) still works, under Advanced.
"""

from __future__ import annotations

import json
import re
import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .config import Settings

KINDS = {"s3": "S3-compatible storage", "b2": "Backblaze B2", "sftp": "A server, by SFTP"}
SECRETS = ("secret_access_key", "application_key", "password", "private_key")
REMOTE = "offsite"
_PLAIN = re.compile(r"^[A-Za-z0-9._/-]{1,300}$")


class OffsiteError(Exception):
    pass


def rclone() -> str | None:
    return shutil.which("rclone")


def _meta(settings: Settings) -> Path:
    return settings.hub_dir / "offsite.json"


def config_path(settings: Settings) -> Path:
    return settings.hub_dir / "offsite.conf"


def _key_path(settings: Settings) -> Path:
    return settings.hub_dir / "offsite.key"


def load(settings: Settings) -> dict[str, Any] | None:
    try:
        value = json.loads(_meta(settings).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def view(settings: Settings) -> dict[str, Any] | None:
    """The saved target without its secrets: which of them are set instead."""
    target = load(settings)
    if target is None:
        return None
    shown = {k: v for k, v in target.items() if k not in SECRETS}
    shown["secrets_set"] = sorted(k for k in SECRETS if target.get(k))
    shown["where"] = where(target)
    return shown


def merged(settings: Settings, given: dict[str, Any]) -> dict[str, Any]:
    """The form's values, keeping saved secrets left blank when the kind hasn't changed."""
    saved = load(settings) or {}
    target = {k: v for k, v in given.items() if v not in (None, "")}
    if saved.get("kind") == target.get("kind"):
        for key in SECRETS:
            if key not in target and saved.get(key):
                target[key] = saved[key]
    return target


def where(target: dict[str, Any]) -> str:
    """Where backups go, in the remote: a bucket and folder, or a path on the SFTP server."""
    if target["kind"] == "sftp":
        return str(target.get("path", "")).rstrip("/") or "studio-backups"
    prefix = str(target.get("prefix", "")).strip("/")
    return f"{target['bucket']}/{prefix}" if prefix else str(target["bucket"])


def describe(target: dict[str, Any]) -> str:
    if target["kind"] == "sftp":
        return f"{target['username']}@{target['host']}:{where(target)}"
    return f"{KINDS[target['kind']]}: {where(target)}"


def _obscure(binary: str, secret: str) -> str:
    """rclone keeps SFTP passwords obscured; the password goes in on stdin, never as an argument."""
    result = subprocess.run(
        [binary, "obscure", "-"], input=secret, capture_output=True, text=True, timeout=30
    )
    if result.returncode:
        raise OffsiteError(f"rclone couldn't take the password: {result.stderr.strip()[-200:]}")
    return result.stdout.strip()


def _ini(values: dict[str, str]) -> str:
    lines = [f"[{REMOTE}]"]
    for key, value in values.items():
        if value:
            lines.append(f"{key} = {value.replace(chr(10), ' ')}")
    return "\n".join(lines) + "\n"


def rclone_config(settings: Settings, target: dict[str, Any], binary: str, key_file: Path) -> str:
    kind = target["kind"]
    if kind == "s3":
        endpoint = str(target.get("endpoint", "")).strip()
        return _ini({
            "type": "s3", "provider": "Other" if endpoint else "AWS", "env_auth": "false",
            "access_key_id": str(target["access_key_id"]),
            "secret_access_key": str(target["secret_access_key"]),
            "region": str(target.get("region", "")), "endpoint": endpoint,
        })  # fmt: skip
    if kind == "b2":
        return _ini({"type": "b2", "account": str(target["key_id"]), "key": str(target["application_key"])})
    values = {"type": "sftp", "host": str(target["host"]), "user": str(target["username"]),
              "port": str(target.get("port") or 22)}  # fmt: skip
    if target.get("private_key"):
        values["key_file"] = str(key_file)
    if target.get("password"):
        values["pass"] = _obscure(binary, str(target["password"]))
    return _ini(values)


def check(target: dict[str, Any]) -> None:
    """Every field the kind needs is there."""
    needed = {
        "s3": ("bucket", "access_key_id", "secret_access_key"),
        "b2": ("bucket", "key_id", "application_key"),
        "sftp": ("host", "username"),
    }.get(str(target.get("kind")))
    if needed is None:
        raise OffsiteError("Choose S3-compatible storage, Backblaze B2 or SFTP")
    missing = [k for k in needed if not target.get(k)]
    if missing:
        raise OffsiteError("Fill in " + ", ".join(k.replace("_", " ") for k in missing))
    if not _PLAIN.match(where(target)):
        raise OffsiteError("Use only letters, digits and . _ - / in the bucket, folder or path")
    if target["kind"] == "sftp" and not (target.get("password") or target.get("private_key")):
        raise OffsiteError("Give a password or a private key for the SFTP server")


def command(binary: str, config: Path, target: dict[str, Any]) -> str:
    # where() is checked to be plain letters, digits and . _ - /, so it needs no quoting; {account}
    # and {name} are quoted as they're filled in.
    destination = f"{REMOTE}:{where(target)}/{{account}}/{{name}}"
    return f"{shlex.quote(binary)} --config {shlex.quote(str(config))} copy {{path}} {destination}"


def prepare(settings: Settings, target: dict[str, Any], folder: Path) -> tuple[str, Path]:
    """Write the target's rclone config into `folder` (a trial) and return its command."""
    binary = rclone()
    if binary is None:
        raise OffsiteError(
            "This StudioHub doesn't have rclone. Update StudioHub, or use a command under Advanced"
        )
    check(target)
    folder.mkdir(parents=True, exist_ok=True)
    key = folder / "offsite.key"
    if target.get("private_key"):
        key.write_text(str(target["private_key"]).strip() + "\n", encoding="utf-8")
        key.chmod(0o600)
    config = folder / "offsite.conf"
    config.write_text(rclone_config(settings, target, binary, key), encoding="utf-8")
    config.chmod(0o600)
    return command(binary, config, target), config


def save(settings: Settings, target: dict[str, Any]) -> str:
    """Keep the target and its rclone config in `_hub/`. Returns the backup command."""
    binary = rclone()
    assert binary is not None
    settings.hub_dir.mkdir(parents=True, exist_ok=True)
    if target.get("private_key"):
        _key_path(settings).write_text(str(target["private_key"]).strip() + "\n", encoding="utf-8")
        _key_path(settings).chmod(0o600)
    else:
        _key_path(settings).unlink(missing_ok=True)
    config = config_path(settings)
    config.write_text(rclone_config(settings, target, binary, _key_path(settings)), encoding="utf-8")
    config.chmod(0o600)
    meta = _meta(settings)
    meta.write_text(json.dumps(target, indent=2), encoding="utf-8")
    meta.chmod(0o600)
    return command(binary, config, target)


def forget(settings: Settings) -> None:
    for path in (_meta(settings), config_path(settings), _key_path(settings)):
        path.unlink(missing_ok=True)
