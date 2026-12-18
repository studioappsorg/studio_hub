"""Iteration F3: app health, logs, and backups of the server's own folders."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient

from studiohub import backups, health, jobs
from studiohub.config import Settings
from studiohub.db import connect, transaction
from studiohub.docker import Container, FakeDocker
from tests.conftest import CaptureMailer


def _containers(settings: Settings, docker: FakeDocker) -> None:
    conn = connect(settings.database_path)
    with transaction(conn):
        for slug in ("mail", "ledger"):
            conn.execute("UPDATE apps SET container = ? WHERE slug = ?", (f"studio-{slug}", slug))
            docker.containers[f"studio-{slug}"] = Container(
                f"studio-{slug}", "img", {}, [], "studioapps", True
            )
    conn.close()


class Apps:
    def __init__(self) -> None:
        self.down: set[str] = set()

    def __call__(
        self, method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        port = "mail" if "9001" in url else "ledger"
        if url.endswith("/_studio/health"):
            if port in self.down:
                raise OSError("Connection refused")
            checks = '[{"id": "database", "status": "ok", "detail": "fine"}]'
            return 200, f'{{"status": "ok", "version": "1", "checks": {checks}}}'.encode()
        return 200, b"{}"


def _tick(settings: Settings, apps: Apps, docker: FakeDocker, mailer: CaptureMailer, at: datetime) -> None:
    jobs.JobRunner(settings, apps, mailer=mailer, inspector=docker, health=True).tick(at)


def test_an_app_that_stops_answering(
    client: TestClient, with_apps: dict[str, str], settings: Settings, mailer: CaptureMailer
) -> None:
    docker, apps = FakeDocker(), Apps()
    _containers(settings, docker)
    start = datetime.now(UTC)
    _tick(settings, apps, docker, mailer, start)
    view = {a["slug"]: a for a in client.get("/_hub/server/health", headers=with_apps).json()["data"]}
    assert view["mail"]["status_name"] == "Running" and view["mail"]["uptime_7_days"] == 100.0
    assert view["mail"]["checks"][0]["id"] == "database"
    assert view["mail"]["container"]["memory_mb"] == 50

    apps.down.add("mail")
    docker.containers["studio-mail"].running = False
    for minute in range(1, 4):
        _tick(settings, apps, docker, mailer, start + timedelta(minutes=minute))
    view = {a["slug"]: a for a in client.get("/_hub/server/health", headers=with_apps).json()["data"]}
    assert view["mail"]["status"] == "stopped" and "refused" in view["mail"]["last_error"]
    assert view["ledger"]["status"] == "running"
    items = client.get("/_hub/me/attention", headers=with_apps).json()["items"]
    assert items[0]["key"] == "apps-down" and items[0]["title"] == "MailStudio isn't responding"
    assert not [e for e in mailer.sent if "responding" in e.subject]

    for minute in range(4, 18):
        _tick(settings, apps, docker, mailer, start + timedelta(minutes=minute))
    down_mail = [e for e in mailer.sent if e.subject == "MailStudio isn't responding"]
    assert len(down_mail) == 1 and down_mail[0].to == "ada@example.com"  # once, to the owner

    apps.down.clear()
    docker.containers["studio-mail"].running = True
    _tick(settings, apps, docker, mailer, start + timedelta(minutes=19))
    assert mailer.sent[-1].subject == "MailStudio is back"
    view = {a["slug"]: a for a in client.get("/_hub/server/health", headers=with_apps).json()["data"]}
    assert view["mail"]["status"] == "running" and view["mail"]["uptime_7_days"] < 100
    assert not [
        i
        for i in client.get("/_hub/me/attention", headers=with_apps).json()["items"]
        if i["key"] == "apps-down"
    ]


def test_updating_isnt_down(
    client: TestClient, with_apps: dict[str, str], settings: Settings, mailer: CaptureMailer
) -> None:
    docker, apps = FakeDocker(), Apps()
    _containers(settings, docker)
    apps.down.add("mail")
    conn = connect(settings.database_path)
    with transaction(conn):
        conn.execute(
            "INSERT INTO installs (id, type, slug, image, status, created_at) VALUES"
            " ('ins_1', 'update_app', 'mail', 'img', 'running', '2026-12-05T00:00:00Z')"
        )
    start = datetime.now(UTC)
    for minute in range(5):
        _tick(settings, apps, docker, mailer, start + timedelta(minutes=minute))
    view = {a["slug"]: a for a in client.get("/_hub/server/health", headers=with_apps).json()["data"]}
    assert view["mail"]["status_name"] == "Updating"


def test_logs_are_masked_and_owner_only(
    client: TestClient, with_apps: dict[str, str], settings: Settings, mailer: CaptureMailer
) -> None:
    docker = FakeDocker()
    _containers(settings, docker)
    docker.log_text = "\n".join(
        [
            "2026-12-05T10:00:00Z INFO started",
            "2026-12-05T10:00:01Z connecting with password=hunter2secret to smtp",
            'json {"api_key": "sk_live_abcdefgh12345"} and Authorization: Bearer abcdefghijklmnop',
            "postgres://ledger:p4ssw0rd@db:5432/x and shc_ABCDEFGHIJKLMNOP",
        ]
    )
    client.app.state.inspector = docker  # type: ignore[attr-defined]
    got = client.get("/_hub/server/apps/mail/logs", headers=with_apps)
    assert got.status_code == 200, got.text
    text = "\n".join(got.json()["lines"])
    for secret in (
        "hunter2secret",
        "sk_live_abcdefgh12345",
        "abcdefghijklmnop",
        "p4ssw0rd",
        "shc_ABCDEFGHIJKLMNOP",
    ):
        assert secret not in text, secret
    assert "INFO started" in text and "password=••••••" in text
    download = client.get("/_hub/server/apps/mail/logs", params={"download": True}, headers=with_apps)
    assert download.headers["content-disposition"] == 'attachment; filename="mail-log.txt"'
    history = client.get("/_hub/history", headers=with_apps).json()["data"]
    assert history[0]["summary"] == "Read MailStudio's log"

    client.post("/_hub/users", json={"email": "ann@example.com", "role": "admin"}, headers=with_apps)
    from tests.conftest import accept_invite

    ann = accept_invite(client, mailer, "ann@example.com", "ann's good password")
    assert client.get("/_hub/server/apps/mail/logs", headers=ann).status_code == 403
    assert client.get("/_hub/server/health", headers=ann).status_code == 200


def test_mask_leaves_ordinary_lines() -> None:
    line = "GET /ledger/api/v1/invoices 200 in 12 ms, key count 3"
    assert health.mask(line) == line


def test_server_backups_hold_apps_and_hub(
    client: TestClient, owner: dict[str, str], settings: Settings
) -> None:
    ledger = settings.data_dir / "_apps" / "ledger"
    ledger.mkdir(parents=True)
    (ledger / "notes.txt").write_text("install-wide")
    made = client.post("/_hub/server/backups", headers=owner)
    assert made.status_code == 201, made.text
    folder = settings.backup_dir / made.json()["path"]
    assert (folder / "_apps" / "ledger" / "notes.txt").read_text() == "install-wide"
    assert (folder / "_hub" / "hub.db").is_file()
    assert not (folder / "_hub" / "backups").exists()  # not the backups themselves
    assert client.get("/_hub/server/backups", headers=owner).json()["data"][0]["kind"] == "manual"

    conn = connect(settings.database_path)
    assert backups.server_backup_due(settings, conn)  # manual ones don't count for the schedule
    backups.server_backup(settings, conn)
    assert not backups.server_backup_due(settings, conn)


def test_server_settings_mail_and_backups(
    client: TestClient, owner: dict[str, str], settings: Settings, monkeypatch: Any
) -> None:
    from studiohub import config

    sent: list[str] = []

    class Trial:
        def __init__(self, s: Settings) -> None:
            self.s = s

        def send(self, email: Any) -> None:
            if self.s.smtp_host == "bad.example":
                raise OSError("refused")
            sent.append(email.to)

    client.app.state.smtp_factory = Trial  # type: ignore[attr-defined]
    view = client.get("/_hub/server/settings", headers=owner).json()
    assert view["backups"] == {"every_hours": 24, "keep": 14, "command": ""}
    mail = {
        "host": "smtp.example.com",
        "mail_from": "Hub <hub@example.com>",
        "send_test_to": "ada@example.com",
    }
    assert (
        client.put(
            "/_hub/server/settings/mail", json={**mail, "host": "bad.example"}, headers=owner
        ).status_code
        == 422
    )
    assert not settings.settings_file.exists()  # nothing saved when the test fails
    ok = client.put("/_hub/server/settings/mail", json={**mail, "password": "pw"}, headers=owner)
    assert ok.status_code == 200 and sent == ["ada@example.com"]
    saved = settings.settings_file.read_text()
    assert "STUDIOHUB_SMTP_HOST=smtp.example.com" in saved and "STUDIOHUB_SMTP_PASSWORD=pw" in saved

    put = client.put(
        "/_hub/server/settings/backups",
        json={"every_hours": 12, "keep": 30, "command": "true"},
        headers=owner,
    )
    assert put.status_code == 200
    assert "STUDIOHUB_BACKUP_KEEP=30" in settings.settings_file.read_text()

    # A setting the server's own environment sets can't be changed here.
    monkeypatch.setattr(config, "SET_ON_SERVER", {"STUDIOHUB_BACKUP_KEEP"})
    from studiohub.api import server_settings

    monkeypatch.setattr(server_settings, "SET_ON_SERVER", {"STUDIOHUB_BACKUP_KEEP"})
    held = client.put("/_hub/server/settings/backups", json={"every_hours": 24, "keep": 5}, headers=owner)
    assert held.status_code == 409 and held.json()["title"] == "That's set on the server"
    assert client.get("/_hub/server/settings", headers=owner).json()["set_on_server"] == ["backup_keep"]


def test_offsite_test_runs_the_command_once(client: TestClient, owner: dict[str, str], tmp_path: Any) -> None:
    out = tmp_path / "remote"
    out.mkdir()
    good = client.post(
        "/_hub/server/settings/backups/test", json={"command": f"cp -r {{path}}/. {out}/"}, headers=owner
    )
    assert good.json()["ok"] is True and (out / "studiohub-test.txt").is_file()
    bad = client.post(
        "/_hub/server/settings/backups/test", json={"command": "echo nope >&2; exit 3"}, headers=owner
    )
    assert bad.json() == {"ok": False, "output": "nope\n"}


def test_the_recovery_key_is_downloaded_once_kept_then_forgotten(
    client: TestClient, owner: dict[str, str]
) -> None:
    shown = client.get("/_hub/server/settings", headers=owner).json()["recovery"]
    assert shown["waiting"] is True and shown["public"].startswith("age1")
    got = client.get("/_hub/server/recovery-key", headers=owner)
    assert got.status_code == 200 and "AGE-SECRET-KEY-" in got.text and shown["public"] in got.text
    assert "attachment" in got.headers["content-disposition"] and got.headers["cache-control"] == "no-store"
    kept = client.post("/_hub/server/recovery-key/kept", headers=owner).json()["recovery"]
    assert kept == {"waiting": False, "public": shown["public"]}
    assert client.get("/_hub/server/recovery-key", headers=owner).status_code == 410
    fresh = client.post("/_hub/server/recovery-key/new", headers=owner).json()["recovery"]
    assert fresh["waiting"] is True and fresh["public"] != shown["public"]
    history = client.get("/_hub/history", headers=owner).json()["data"]
    assert sum(h["action"] == "server.recovery_key" for h in history) == 3


def test_environment_wins_over_saved_settings(tmp_path: Any, monkeypatch: Any) -> None:
    from studiohub import config

    hub = tmp_path / "data" / "_hub"
    hub.mkdir(parents=True)
    (hub / "settings.env").write_text(
        "STUDIOHUB_BACKUP_KEEP=5\nSTUDIOHUB_SMTP_HOST=saved.example\nSTUDIOHUB_BASE_URL=https://saved.example\n"
    )
    monkeypatch.setenv("STUDIOHUB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("STUDIOHUB_BACKUP_KEEP", "9")
    monkeypatch.setenv("STUDIOHUB_BASE_URL", "http://1.2.3.4")
    monkeypatch.delenv("STUDIOHUB__SET_ON_SERVER", raising=False)
    for key in ("STUDIOHUB_SMTP_HOST",):
        monkeypatch.delenv(key, raising=False)
    loaded = config.Settings.from_env()
    assert loaded.backup_keep == 9  # the server's own environment
    assert loaded.smtp_host == "saved.example"  # saved on the Server screen
    assert loaded.base_url == "https://saved.example"  # the domain the wizard chose
    assert {"STUDIOHUB_BACKUP_KEEP"} == config.SET_ON_SERVER
    monkeypatch.delenv("STUDIOHUB__SET_ON_SERVER", raising=False)
