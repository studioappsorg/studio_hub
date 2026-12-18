"""Encrypted off-site copies of backups (Inbox design §8.1; hub 0.22).

Every backup that leaves the server is one file, `<backup>.tar.gz.age`: the backup's folder,
zipped, then encrypted with age (X25519) to two keys:

- the **install's backup key**, kept in `_hub/backup-keys/backup.key` (readable by the hub alone, and in
  no backup), so this server can open its own copies;
- the **recovery key**, which the owner downloads once (Backups > *Keep your recovery key*) and
  keeps somewhere safe. Only its public half stays on the server. It opens any copy on a new
  server when this one is gone: `studiohub open-backup FILE --key recovery-key.txt --to DIR`, or
  the age tool itself (`age -d -i recovery-key.txt FILE | tar xz`).

Until the owner says they've kept the recovery key, its secret half waits in
`_hub/backup-keys/recovery.pending`, so it can still be downloaded; then it's deleted.

Backups on the server itself stay as folders: restoring one is instant, and the server's own disk
is the encrypted data volume where `studioapps encrypt` has set one up (studio-edge 0.2).
"""

from __future__ import annotations

import os
import shutil
import tarfile
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import pyrage  # type: ignore[import-untyped]
from pyrage import x25519

from .config import Settings

SUFFIX = ".tar.gz.age"
KEYS = "backup-keys"
"""The folder in `_hub/` the keys are in, left out of every backup."""


class SealedError(Exception):
    """Couldn't open a copy: the wrong key, or not one of ours."""


def keys_dir(settings: Settings) -> Path:
    return settings.hub_dir / KEYS


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.write(text)


def _new_recovery(settings: Settings) -> None:
    identity = x25519.Identity.generate()
    folder = keys_dir(settings)
    made = datetime.now(UTC).strftime("%Y-%m-%d")
    _write_private(
        folder / "recovery.pending",
        f"# StudioHub recovery key, made {made} for {settings.base_url}\n"
        f"# Opens every off-site copy of this server's backups. Keep it somewhere safe, away from\n"
        f"# the server: anyone with it can read the backups.\n"
        f"# public key: {identity.to_public()}\n{identity}\n",
    )
    _write_private(folder / "recovery.pub", f"{identity.to_public()}\n")


def ensure(settings: Settings) -> None:
    """The install's backup key and a recovery key, made the first time they're needed."""
    folder = keys_dir(settings)
    if not (folder / "backup.key").exists():
        _write_private(folder / "backup.key", f"{x25519.Identity.generate()}\n")
    if not (folder / "recovery.pub").exists():
        _new_recovery(settings)


def _identity(path: Path) -> x25519.Identity:
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("AGE-SECRET-KEY-"):
            try:
                return x25519.Identity.from_str(line)
            except pyrage.IdentityError as exc:
                raise SealedError(f"{path.name} isn't a key") from exc
    raise SealedError(f"{path.name} has no key in it")


def recipients(settings: Settings) -> list[x25519.Recipient]:
    ensure(settings)
    folder = keys_dir(settings)
    found = [_identity(folder / "backup.key").to_public()]
    public = (folder / "recovery.pub").read_text(encoding="utf-8").strip()
    found.append(x25519.Recipient.from_str(public))
    return found


def recovery(settings: Settings) -> dict[str, object]:
    """Whether the owner still has to download and keep the recovery key."""
    ensure(settings)
    folder = keys_dir(settings)
    return {
        "waiting": (folder / "recovery.pending").exists(),
        "public": (folder / "recovery.pub").read_text(encoding="utf-8").strip(),
    }


def recovery_text(settings: Settings) -> str | None:
    """The recovery key to download, until the owner has said they've kept it."""
    ensure(settings)
    pending = keys_dir(settings) / "recovery.pending"
    return pending.read_text(encoding="utf-8") if pending.exists() else None


def recovery_kept(settings: Settings) -> None:
    (keys_dir(settings) / "recovery.pending").unlink(missing_ok=True)


def recovery_replace(settings: Settings) -> None:
    """A new recovery key for copies from now on (the old one still opens older copies)."""
    ensure(settings)
    _new_recovery(settings)


def seal(settings: Settings, folder: Path, out_dir: Path) -> Path:
    """The backup folder as one encrypted file in `out_dir`."""
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{folder.name}{SUFFIX}"
    with tempfile.NamedTemporaryFile(dir=out_dir, suffix=".tar.gz", delete=False) as plain:
        plain_path = Path(plain.name)
    try:
        with tarfile.open(plain_path, "w:gz") as tar:
            tar.add(folder, arcname=folder.name)
        pyrage.encrypt_file(str(plain_path), str(target), recipients(settings))
    finally:
        plain_path.unlink(missing_ok=True)
    return target


def open_sealed(path: Path, key_file: Path, to: Path) -> Path:
    """Decrypt and unpack a copy into `to`; returns the backup's folder."""
    identity = _identity(key_file)
    to.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=to, suffix=".tar.gz", delete=False) as plain:
        plain_path = Path(plain.name)
    try:
        try:
            pyrage.decrypt_file(str(path), str(plain_path), [identity])
        except pyrage.DecryptError as exc:
            raise SealedError("That key doesn't open this copy") from exc
        with tarfile.open(plain_path, "r:gz") as tar:
            names = tar.getnames()
            tar.extractall(to, filter="data")
    finally:
        plain_path.unlink(missing_ok=True)
    top = names[0].split("/", 1)[0] if names else ""
    return to / top


def staging(settings: Settings, name: str) -> Path:
    """Where a copy waits while it's sent: a folder of its own holding just the encrypted file."""
    folder = settings.backup_dir / ".offsite" / name
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    return folder
