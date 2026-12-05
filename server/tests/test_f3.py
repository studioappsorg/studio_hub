"""Iteration F3: app health, logs, and backups of the server's own folders."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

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
