"""Iteration F3: changing the hub's domain after setup, and undoing it (design §9)."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from studiohub import domain, runner
from studiohub.app import create_app
from studiohub.config import Settings
from studiohub.db import connect, transaction
from tests.conftest import OWNER, CaptureMailer, sign_in
from tests.test_runner import V1, job, make_runner, queue
from tests.test_runner import server as runner_server  # noqa: F401  (a fixture)

IP = "203.0.113.10"
OLD, NEW = "studio.acme.test", "studio.acme2.test"


@pytest.fixture
def named(runner_server: Settings) -> Settings:  # noqa: F811  (the imported fixture)
    return dataclasses.replace(runner_server, caddy_site=OLD, base_url=f"https://{OLD}", public_ip=IP)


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
    assert "302" not in _routes(_at(named, OLD))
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
