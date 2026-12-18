"""Iteration 8: backups, restores, exports and deleting accounts."""

from __future__ import annotations

import dataclasses
import io
import json
import sqlite3
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pyrage import x25519

from studiohub import backups, sealed
from studiohub.app import create_app
from studiohub.config import Settings
from studiohub.db import connect, transaction
from tests.conftest import OWNER, CaptureMailer, accept_invite, sign_in


def app_db(settings: Settings) -> Path:
    return settings.data_dir / "acme-bakery" / "mail" / "mailstudio.db"


def write_app_data(settings: Settings, rows: list[str]) -> None:
    """Stand in for MailStudio's data: a database (in WAL mode, like the app's) and an image."""
    path = app_db(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("CREATE TABLE IF NOT EXISTS lists (name TEXT)")
    conn.execute("DELETE FROM lists")
    conn.executemany("INSERT INTO lists VALUES (?)", [(r,) for r in rows])
    conn.commit()
    conn.close()
    (path.parent / "assets").mkdir(exist_ok=True)
    (path.parent / "assets" / "logo.png").write_bytes(b"\x89PNG fake")


def lists(settings: Settings) -> list[str]:
    conn = sqlite3.connect(app_db(settings))
    names = [r[0] for r in conn.execute("SELECT name FROM lists ORDER BY name")]
    conn.close()
    return names


def account(settings: Settings) -> sqlite3.Row:
    conn = connect(settings.database_path)
    row: sqlite3.Row = conn.execute("SELECT * FROM accounts").fetchone()
    conn.close()
    return row


def test_done_when_restored_from_last_nights_backup(
    client: TestClient, with_apps: dict[str, str], settings: Settings
) -> None:
    write_app_data(settings, ["Regulars"])
    # Last night's scheduled backup, as the job runner makes it.
    conn = connect(settings.database_path)
    assert [a["username"] for a in backups.due_for_backup(settings, conn)] == ["acme-bakery"]
    nightly = backups.backup(settings, conn, account(settings), "scheduled")
    assert backups.due_for_backup(settings, conn) == []
    conn.close()
    snapshot = settings.backup_dir / nightly["path"] / "mail"
    assert (snapshot / "mailstudio.db").is_file() and (snapshot / "assets" / "logo.png").is_file()
    assert not list(snapshot.glob("*-wal"))

    write_app_data(settings, ["Regulars", "Oops, a mistake"])
    listed = client.get("/_hub/backups").json()["data"]
    assert [b["kind"] for b in listed] == ["scheduled"]
    assert client.post(f"/_hub/backups/{listed[0]['id']}/restore", json={"confirm": False},
                       headers=with_apps).status_code == 422  # fmt: skip
    restored = client.post(
        f"/_hub/backups/{listed[0]['id']}/restore", json={"confirm": True}, headers=with_apps
    )
    assert restored.status_code == 200
    assert lists(settings) == ["Regulars"]
    # The state just before the restore was kept, so the restore can be undone.
    kinds = [b["kind"] for b in client.get("/_hub/backups").json()["data"]]
    assert sorted(kinds) == ["before-restore", "scheduled"]
    # Apps are asked to fetch people again.
    conn = connect(settings.database_path)
    assert (
        conn.execute("SELECT COUNT(*) FROM jobs WHERE type = 'sync' AND status = 'pending'").fetchone()[0]
        == 2
    )
    assert conn.execute("SELECT status FROM accounts").fetchone()[0] == "active"
    conn.close()


def test_only_the_owner_restores(
    client: TestClient, with_apps: dict[str, str], settings: Settings, mailer: CaptureMailer
) -> None:
    write_app_data(settings, ["A"])
    made = client.post("/_hub/backups", headers=with_apps).json()
    client.post("/_hub/users", json={"email": "cy@example.com", "role": "admin"}, headers=with_apps)
    admin = accept_invite(client, mailer, "cy@example.com", "cy's good password")
    assert client.get("/_hub/backups").status_code == 200
    assert client.post("/_hub/backups", headers=admin).status_code == 201
    assert (
        client.post(f"/_hub/backups/{made['id']}/restore", json={"confirm": True}, headers=admin).status_code
        == 403
    )
    assert client.get("/_hub/account/export").status_code == 403


def test_keeps_only_the_newest_scheduled_backups(client: TestClient, with_apps: dict[str, str],
                                                  settings: Settings) -> None:  # fmt: skip
    write_app_data(settings, ["A"])
    keep_two = dataclasses.replace(settings, backup_keep=2)
    conn = connect(settings.database_path)
    made = [backups.backup(keep_two, conn, account(settings), "scheduled")["path"] for _ in range(3)]
    manual = backups.backup(keep_two, conn, account(settings), "manual")["path"]
    conn.close()
    assert not (settings.backup_dir / made[0]).exists()
    assert all((settings.backup_dir / p).exists() for p in (*made[1:], manual))


def test_off_site_command(
    client: TestClient, with_apps: dict[str, str], settings: Settings, tmp_path: Path
) -> None:
    write_app_data(settings, ["A"])
    remote = tmp_path / "remote"
    remote.mkdir()
    offsite = dataclasses.replace(settings, backup_command=f"cp -r {{path}} {remote}/{{account}}")
    conn = connect(settings.database_path)
    result = backups.backup(offsite, conn, account(settings), "manual")
    assert result["offsite"] == "copied"
    # What leaves the server is one encrypted file, never the backup itself.
    sent = list((remote / "acme-bakery").iterdir())
    assert [p.name for p in sent] == [f"{Path(result['path']).name}.tar.gz.age"]
    assert b"SQLite format" not in sent[0].read_bytes()
    assert not (settings.backup_dir / ".offsite" / Path(result["path"]).name).exists()
    # The recovery key opens it on another server; so does this server's own backup key.
    key = tmp_path / "recovery-key.txt"
    key.write_text(sealed.recovery_text(settings) or "")
    opened = sealed.open_sealed(sent[0], key, tmp_path / "restored")
    assert (opened / "mail" / "mailstudio.db").is_file()
    again = sealed.open_sealed(sent[0], sealed.keys_dir(settings) / "backup.key", tmp_path / "again")
    assert (again / "mail" / "mailstudio.db").is_file()
    wrong = tmp_path / "wrong.txt"
    wrong.write_text(f"{x25519.Identity.generate()}\n")
    with pytest.raises(sealed.SealedError):
        sealed.open_sealed(sent[0], wrong, tmp_path / "nope")
    # The server's own backups leave the backup keys out.
    server = backups.server_backup(offsite, conn)
    assert not (settings.backup_dir / server["path"] / "_hub" / sealed.KEYS).exists()
    failing = dataclasses.replace(settings, backup_command="false")
    assert backups.backup(failing, conn, account(settings), "manual")["offsite"].startswith("failed")
    conn.close()


def test_done_when_an_export_imports_into_a_second_hub(
    client: TestClient, with_apps: dict[str, str], settings: Settings, mailer: CaptureMailer, tmp_path: Path
) -> None:
    write_app_data(settings, ["Regulars", "VIPs"])
    bo = {"email": "bo@example.com", "name": "Bo", "grants": [{"app": "mail", "role": "editor"}]}
    made = client.post("/_hub/users", json=bo, headers=with_apps).json()
    team = client.post("/_hub/teams", json={"name": "Front desk"}, headers=with_apps).json()  # F8
    client.put(f"/_hub/teams/{team['id']}/apps/mail", json={"role": "owner"}, headers=with_apps)
    client.put(f"/_hub/teams/{team['id']}/people", json={"people": [made["id"]]}, headers=with_apps)
    accept_invite(client, mailer, "bo@example.com", "bo's good password")
    sign_in(client, OWNER["email"], OWNER["password"])
    response = client.get("/_hub/account/export")
    assert response.status_code == 200 and response.headers["content-type"] == "application/zip"
    assert 'filename="acme-bakery-' in response.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        names = archive.namelist()
        manifest = json.loads(archive.read("account.json"))
    assert "data/mail/mailstudio.db" in names and "data/mail/assets/logo.png" in names
    assert {u["email"] for u in manifest["users"]} == {"ada@example.com", "bo@example.com"}
    assert next(u for u in manifest["users"] if u["email"] == "bo@example.com")["grants"] == {
        "mail": "editor"
    }
    assert manifest["teams"] == [
        {"name": "Front desk", "description": "", "people": ["bo@example.com"], "apps": {"mail": "owner"}}
    ]

    # A second hub, with MailStudio registered, takes the export.
    second = Settings(data_dir=tmp_path / "second", web_dir=settings.web_dir, run_jobs=False)
    with TestClient(create_app(second, mailer=CaptureMailer())) as other:
        conn = connect(second.database_path)
        from studiohub import apps
        from tests.conftest import MAIL_MANIFEST

        with transaction(conn):
            apps.register(conn, apps.Manifest.model_validate(MAIL_MANIFEST), "http://127.0.0.1:9001")
        name = backups.import_account(second, conn, response.content)
        assert name == "acme-bakery"
        try:
            backups.import_account(second, conn, response.content)
            raise AssertionError("imported twice")
        except ValueError as exc:
            assert "already" in str(exc)
        conn.close()
        # Everyone signs in with the passwords they had, and has the same access.
        bo = other.post("/_hub/login", json={"email": "bo@example.com", "password": "bo's good password"})
        assert bo.status_code == 200
        assert [a["slug"] for a in other.get("/_hub/me/apps").json()["data"]] == ["mail"]
        check = connect(second.database_path)
        roles = check.execute(
            "SELECT g.role, g.direct_role FROM grants g JOIN users u ON u.id = g.user_id WHERE u.email = ?",
            ("bo@example.com",),
        ).fetchone()
        check.close()
        assert (roles["role"], roles["direct_role"]) == ("owner", "editor")  # the team came back too
    assert lists(dataclasses.replace(settings, data_dir=second.data_dir)) == ["Regulars", "VIPs"]


def test_unsafe_exports_are_refused(settings: Settings, client: TestClient, owner: dict[str, str]) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        account = {"username": "evil", "display_name": "E", "plan": "free", "created_at": ""}
        manifest = {"format": "studiohub-account", "version": 1, "apps": [], "users": [], "account": account}
        archive.writestr("account.json", json.dumps(manifest))
        archive.writestr("data/../../escape.txt", "x")
    conn = connect(settings.database_path)
    try:
        backups.import_account(settings, conn, buffer.getvalue())
        raise AssertionError("accepted an unsafe path")
    except ValueError as exc:
        assert "Unsafe" in str(exc)
    finally:
        conn.close()
    assert not (settings.data_dir.parent / "escape.txt").exists()


def test_deleting_an_account(client: TestClient, with_apps: dict[str, str], settings: Settings) -> None:
    write_app_data(settings, ["A"])
    assert (
        client.post("/_hub/account/delete", json={"password": "wrong"}, headers=with_apps).status_code == 422
    )
    when = client.post("/_hub/account/delete", json={"password": OWNER["password"]}, headers=with_apps).json()
    assert when["delete_after"]
    assert client.get("/_hub/session").json()["account"]["delete_after"] == when["delete_after"]
    me = client.get("/_hub/session").json()["user"]
    client.put(f"/_hub/users/{me['id']}/apps/mail", json={"role": "owner"}, headers=with_apps)
    gate = {"X-Forwarded-Method": "GET", "X-Forwarded-Uri": "/mail/", "Accept": "text/html"}
    assert client.get("/_hub/auth", headers=gate, follow_redirects=False).status_code == 410

    assert client.post("/_hub/account/keep", headers=with_apps).json() == {"delete_after": None}
    assert client.get("/_hub/auth", headers=gate, follow_redirects=False).status_code == 200

    client.post("/_hub/account/delete", json={"password": OWNER["password"]}, headers=with_apps)
    conn = connect(settings.database_path)
    assert backups.purge_due(settings, conn) == []  # not yet
    with transaction(conn):
        conn.execute("UPDATE accounts SET delete_after = '2000-01-01T00:00:00.000Z'")
    assert backups.purge_due(settings, conn) == ["acme-bakery"]
    assert conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
    conn.close()
    assert not (settings.data_dir / "acme-bakery").exists()
