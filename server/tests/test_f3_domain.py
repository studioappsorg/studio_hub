"""Iteration F3: changing the hub's domain after setup and undoing it, and automatic updates
for each app inside an update window, and off-site targets as a form (design §9)."""

from __future__ import annotations

import dataclasses
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from studiohub import backups, domain, runner, updates
from studiohub.app import create_app
from studiohub.config import Settings
from studiohub.db import connect, migrate, transaction
from tests.conftest import OWNER, CaptureMailer, sign_in
from tests.test_runner import (  # noqa: F401  (fixtures)
    BROKEN,
    V1,
    V2,
    app_row,
    job,
    made,
    make_runner,
    queue,
    server,
)

IP = "203.0.113.10"
OLD, NEW = "studio.acme.test", "studio.acme2.test"


@pytest.fixture
def named(server: Settings) -> Settings:  # noqa: F811  (the imported fixture)
    return dataclasses.replace(server, caddy_site=OLD, base_url=f"https://{OLD}", public_ip=IP)


def _at(settings: Settings, host: str) -> Settings:
    return dataclasses.replace(settings, caddy_site=host, base_url=f"https://{host}")


class Secure:
    """Answers https://<domain>/_hub/health for the domains Caddy has a certificate for."""

    def __init__(self, *ready: str) -> None:
        self.ready = set(ready)
        self.asked: list[str] = []

    def __call__(self, url: str) -> tuple[int, bytes]:
        self.asked.append(url)
        host = url.split("://", 1)[1].split("/", 1)[0]
        return (200, b'{"status":"ok"}') if host in self.ready else (0, b"")


def _hub(settings: Settings, mailer: CaptureMailer, loads: list[str], secure: Secure) -> TestClient:
    client = TestClient(create_app(settings, mailer=mailer), base_url="https://testserver")
    client.__enter__()
    state = client.app.state  # type: ignore[attr-defined]
    state.site_writer = loads.append
    state.resolver = lambda name: {IP} if name in (OLD, NEW) else {"198.51.100.1"}
    state.http_get = secure
    state.domain_timing = {"wait": 0.2, "poll": 0.05}
    return client


def _routes(settings: Settings) -> str:
    conn = connect(settings.database_path)
    try:
        return runner.routes_config(settings, conn)
    finally:
        conn.close()


def test_domain_change_moves_hub_and_apps_and_can_be_undone(named: Settings, mailer: CaptureMailer) -> None:
    loads: list[str] = []
    client = _hub(named, mailer, loads, Secure(OLD, NEW))
    owner = {"X-CSRF-Token": client.post("/_hub/setup", json=OWNER).json()["csrf_token"]}
    r, docker, _, _ = make_runner(named)
    assert job(named, queue(named, "install_app", image=V1))["status"] == "pending"
    r.tick()
    assert docker.containers["echo-111111111111"].env["ECHO_URL"] == f"https://{OLD}/echo"

    shown = client.get("/_hub/server/domain").json()
    assert shown["domain"] == OLD and shown["can_undo"] is False and shown["public_ip"] == IP

    # The DNS check, as in the wizard.
    assert client.post("/_hub/server/domain/check", json={"domain": "https://Studio.Acme2.test/"},
                       headers=owner).json()["ok"] is True  # fmt: skip
    elsewhere = client.post("/_hub/server/domain/check", json={"domain": "studio.other.test"}, headers=owner)
    assert elsewhere.json()["ok"] is False and elsewhere.json()["record"]["value"] == IP

    # Typing the domain again confirms it.
    wrong = client.put(
        "/_hub/server/domain", json={"domain": NEW, "confirm": "studio.acme.test"}, headers=owner
    )
    assert wrong.status_code == 422 and loads == []
    moved = client.put("/_hub/server/domain", json={"domain": NEW, "confirm": NEW}, headers=owner)
    assert moved.status_code == 200, moved.text
    body = moved.json()
    assert body["next_url"] == f"https://{NEW}/" and body["previous"] == OLD and body["apps"] == 1

    # Both addresses while the certificate was checked, then the new one with the old redirecting.
    assert f"\n{NEW}, {OLD} {{\n" in loads[-2]
    assert f"\n{NEW} {{\n" in loads[-1] and f"\n{OLD} {{\n\tredir https://{NEW}{{uri}} 302\n}}" in loads[-1]
    assert f"http://{IP} {{\n\tredir https://{NEW}{{uri}} 308" in loads[-1]
    saved = named.settings_file.read_text()
    assert f"STUDIOHUB_BASE_URL=https://{NEW}" in saved and f"STUDIOHUB_CADDY_SITE={NEW}" in saved

    # The app moves once the hub runs at the new address, not before.
    assert r.tick() is False
    moved_hub = _at(named, NEW)
    r2, _, loads2, _ = make_runner(moved_hub)
    r2.docker = docker
    r2.get = r.get
    assert r2.tick() is True
    conn = connect(named.database_path)
    done = conn.execute("SELECT * FROM installs WHERE type = 'reconfigure_app'").fetchone()
    conn.close()
    assert done["status"] == "done", done["log"]
    (container,) = docker.containers.values()
    assert container.name != "echo-111111111111" and container.image == V1
    assert container.env["ECHO_URL"] == f"https://{NEW}/echo"
    assert (
        f"reverse_proxy {container.name}:9009" in loads2[-1]
        and f"redir https://{NEW}{{uri}} 302" in loads2[-1]
    )

    # The hub after its restart: the old domain is shown, and the change can be undone.
    client2 = _hub(moved_hub, mailer, loads, Secure(OLD, NEW))
    owner2 = sign_in(client2, OWNER["email"], OWNER["password"])
    shown = client2.get("/_hub/server/domain").json()
    assert shown["domain"] == NEW and shown["previous"] == OLD and shown["can_undo"] is True
    assert client2.post("/_hub/server/domain/undo", json={"confirm": NEW}, headers=owner2).status_code == 422
    back = client2.post("/_hub/server/domain/undo", json={"confirm": OLD}, headers=owner2)
    assert back.status_code == 200, back.text
    assert back.json()["domain"] == OLD and back.json()["previous"] == NEW
    assert f"\n{NEW} {{\n\tredir https://{OLD}{{uri}} 302" in loads[-1]
    assert f"STUDIOHUB_BASE_URL=https://{OLD}" in named.settings_file.read_text()
    history = client2.get("/_hub/history", headers=owner2).json()["data"]
    assert {"server.domain", "server.domain_undone"} <= {h["action"] for h in history}

    # After 30 days the old domain stops redirecting.
    assert domain.expire(connect(named.database_path)) is False
    conn = connect(named.database_path)
    with transaction(conn):
        old_time = (datetime.now(UTC) - timedelta(days=31)).isoformat().replace("+00:00", "Z")
        conn.execute("UPDATE server_state SET value = ? WHERE key = 'domain_changed_at'", (old_time,))
    assert domain.expire(conn) is True
    conn.close()
    assert "} 302" not in _routes(_at(named, OLD))  # no temporary redirect left (ids can contain 302)
    assert client2.post("/_hub/server/domain/undo", json={"confirm": NEW}, headers=owner2).status_code == 409


def test_nothing_changes_without_dns_or_a_certificate(named: Settings, mailer: CaptureMailer) -> None:
    loads: list[str] = []
    secure = Secure(OLD)  # Caddy never gets a certificate for the new one
    client = _hub(named, mailer, loads, secure)
    owner = {"X-CSRF-Token": client.post("/_hub/setup", json=OWNER).json()["csrf_token"]}

    elsewhere = client.put("/_hub/server/domain", json={"domain": "studio.other.test",
                           "confirm": "studio.other.test"}, headers=owner)  # fmt: skip
    assert elsewhere.status_code == 409 and "198.51.100.1" in elsewhere.json()["detail"] and loads == []

    refused = client.put("/_hub/server/domain", json={"domain": NEW, "confirm": NEW}, headers=owner)
    assert refused.status_code == 502 and refused.json()["type"].endswith("no-certificate")
    assert secure.asked and secure.asked[0] == f"https://{NEW}/_hub/health"
    assert f"\n{NEW}, {OLD} {{" in loads[0] and f"\n{OLD} {{\n" in loads[-1] and NEW not in loads[-1]
    assert not named.settings_file.exists()
    shown = client.get("/_hub/server/domain").json()
    assert shown["domain"] == OLD and shown["previous"] is None

    same = client.put("/_hub/server/domain", json={"domain": OLD, "confirm": OLD}, headers=owner)
    assert same.status_code == 409


def test_hosted_hubs_have_no_domain_screen(tmp_path: Path, mailer: CaptureMailer) -> None:
    hosted = Settings(
        data_dir=tmp_path / "data", base_url="https://getstudioapps.test", hosted=True, run_jobs=False
    )
    client = TestClient(create_app(hosted, mailer=mailer))
    client.__enter__()
    assert client.get("/_hub/server/domain").status_code in (401, 403, 404)


# ------------------------------------------------------------------------------- updates


def test_apps_update_themselves_inside_the_window(
    server: Settings,  # noqa: F811
    made: tuple[TestClient, dict[str, str]],  # noqa: F811
) -> None:
    client, owner = made
    r, _, _, _ = make_runner(server)
    queue(server, "install_app", image=V1)
    r.tick()
    catalog = Path(server.catalog)
    entries = json.loads(catalog.read_text())
    catalog.write_text(json.dumps([{**entries[0], "image": V2, "version": "2.0.0"}]))

    shown = client.get("/_hub/server/updates").json()
    assert shown["hub"] == "notify" and shown["window"] == {"any": True}
    assert shown["apps"][0] == {"slug": "echo", "name": "Echo", "version": "1.0.0", "latest": "2.0.0",
                                "update_available": True, "updates": "notify"}  # fmt: skip
    conn = connect(server.database_path)
    assert updates.auto_update_apps(server, conn) == []  # notify only: nothing happens

    # Automatic, from two hours from now for an hour: not yet.
    now = datetime.now(UTC)
    later = now + timedelta(hours=2)
    window = {"any": False, "start": later.hour, "end": (later.hour + 1) % 24, "zone": "UTC"}
    saved = client.put(
        "/_hub/server/updates", json={"apps": {"echo": "auto"}, "window": window}, headers=owner
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["apps"][0]["updates"] == "auto" and saved.json()["window"]["start"] == later.hour
    assert conn.execute("SELECT COUNT(*) FROM installs WHERE type = 'update_app'").fetchone()[0] == 0
    assert updates.auto_update_apps(server, conn, now) == []
    assert updates.auto_update_apps(server, conn, later) == ["echo"]
    assert updates.auto_update_apps(server, conn, later) == []  # already waiting
    r.tick()
    assert app_row(server)["image"] == V2

    # A version whose update fails isn't tried again on its own.
    catalog.write_text(json.dumps([{**entries[0], "image": BROKEN, "version": "3.0.0"}]))
    assert updates.auto_update_apps(server, conn, later) == ["echo"]
    r.tick()
    assert app_row(server)["image"] == V2
    assert updates.auto_update_apps(server, conn, later) == []
    conn.close()

    history = client.get("/_hub/history", headers=owner).json()["data"]
    assert any(h["action"] == "server.updates" and "Echo updates itself" in h["summary"] for h in history)
    bad = client.put(
        "/_hub/server/updates", json={"window": {**window, "zone": "Mars/Olympus"}}, headers=owner
    )
    assert bad.status_code == 422
    assert (
        client.put("/_hub/server/updates", json={"apps": {"nope": "auto"}}, headers=owner).status_code == 404
    )


def test_the_window_can_run_past_midnight(settings: Settings) -> None:
    migrate(settings)
    conn = connect(settings.database_path)
    with transaction(conn):
        updates.set_window(conn, 22, 4, "Australia/Perth")  # UTC+8
    at = datetime(2026, 12, 6, tzinfo=UTC)
    assert updates.in_window(conn, at.replace(hour=15))  # 11 pm in Perth
    assert updates.in_window(conn, at.replace(hour=19))  # 3 am
    assert not updates.in_window(conn, at.replace(hour=20))  # 4 am
    assert not updates.in_window(conn, at.replace(hour=4))  # noon
    with pytest.raises(ValueError):
        updates.set_window(conn, 3, 3, "UTC")
    conn.close()


# ------------------------------------------------------------------------------- off-site


FAKE_RCLONE = """#!/bin/sh
# Stands in for rclone: "obscure -" scrambles stdin; "copy SRC REMOTE:DEST" copies into $FAKE_REMOTE.
if [ "$1" = "obscure" ]; then printf 'obscured-'; cat; exit 0; fi
conf="$2"; src="$4"; dest="${5#offsite:}"
grep -q "^type = " "$conf" || { echo "no config" >&2; exit 2; }
grep -q "wrong" "$conf" && { echo "403 Forbidden: bad key" >&2; exit 1; }
mkdir -p "$FAKE_REMOTE/$dest" && cp -r "$src"/. "$FAKE_REMOTE/$dest/" && echo "copied $src to $dest"
"""


@pytest.fixture
def fake_rclone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "rclone"
    script.write_text(FAKE_RCLONE)
    script.chmod(0o755)
    remote = tmp_path / "remote"
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_REMOTE", str(remote))
    return remote


def test_offsite_targets_as_a_form(
    client: TestClient, owner: dict[str, str], settings: Settings, fake_rclone: Path
) -> None:
    assert client.get("/_hub/server/settings").json()["offsite"] is None
    b2 = {
        "kind": "b2",
        "bucket": "acme-backups",
        "prefix": "studio",
        "key_id": "K001",
        "application_key": "wrong",
    }
    refused = client.put("/_hub/server/settings/offsite", json=b2, headers=owner)
    assert refused.status_code == 422 and "403 Forbidden" in refused.json()["detail"]
    assert not (settings.hub_dir / "offsite.conf").exists() and not settings.settings_file.exists()
    missing = client.put("/_hub/server/settings/offsite", json={"kind": "b2", "bucket": "x"}, headers=owner)
    assert missing.status_code == 422 and "key id" in missing.json()["detail"]
    sneaky = client.put("/_hub/server/settings/offsite", json={**b2, "bucket": "a; rm -rf /"}, headers=owner)
    assert sneaky.status_code == 422

    saved = client.put(
        "/_hub/server/settings/offsite", json={**b2, "application_key": "K001secret"}, headers=owner
    )
    assert saved.status_code == 200, saved.text
    assert (fake_rclone / "acme-backups/studio/_test/studiohub-test/studiohub-test.txt").exists()
    shown = client.get("/_hub/server/settings").json()
    assert shown["offsite"]["kind"] == "b2" and shown["offsite"]["secrets_set"] == ["application_key"]
    assert "K001secret" not in str(shown) and shown["rclone"] is True
    conf = (settings.hub_dir / "offsite.conf").read_text()
    assert "type = b2" in conf and "key = K001secret" in conf
    assert oct((settings.hub_dir / "offsite.conf").stat().st_mode)[-3:] == "600"
    assert "offsite:acme-backups/studio/{account}/{name}" in settings.settings_file.read_text()

    # The real backups use it: each lands in a folder of its own, under its account.
    acme = connect(settings.database_path).execute("SELECT * FROM accounts").fetchone()
    saved_command = settings.settings_file.read_text().split("STUDIOHUB_BACKUP_COMMAND=")[1].split("\n")[0]
    copied = backups.backup(dataclasses.replace(settings, backup_command=saved_command),
                            connect(settings.database_path), acme, "manual")  # fmt: skip
    assert copied["offsite"] == "copied"
    assert (fake_rclone / "acme-backups/studio" / acme["username"] / Path(copied["path"]).name).is_dir()

    # Changing the folder keeps the key. SFTP takes a password, kept obscured in rclone's config.
    kept = client.put("/_hub/server/settings/offsite", json={**b2, "application_key": None, "prefix": "hub"},
                      headers=owner)  # fmt: skip
    assert kept.status_code == 200 and "key = K001secret" in (settings.hub_dir / "offsite.conf").read_text()
    sftp = {"kind": "sftp", "host": "backup.example.com", "username": "studio", "password": "hunter2",
            "path": "/srv/backups"}  # fmt: skip
    assert client.put("/_hub/server/settings/offsite", json=sftp, headers=owner).status_code == 200
    conf = (settings.hub_dir / "offsite.conf").read_text()
    assert "pass = obscured-hunter2" in conf and "pass = hunter2" not in conf

    gone = client.delete("/_hub/server/settings/offsite", headers=owner)
    assert gone.status_code == 200 and client.get("/_hub/server/settings").json()["offsite"] is None
    assert "STUDIOHUB_BACKUP_COMMAND=\n" in settings.settings_file.read_text()
    history = client.get("/_hub/history", headers=owner).json()["data"]
    assert any(h["action"] == "server.offsite" and "Backblaze B2" in h["summary"] for h in history)
