"""Iteration 11: a fresh server's first run."""

from __future__ import annotations

import dataclasses
import stat
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from studiohub.app import create_app
from studiohub.config import Settings, _overlay, save_settings
from studiohub.edge import EdgeRefused
from studiohub.mailer import Email
from tests.conftest import OWNER, CaptureMailer


@pytest.fixture
def fresh(settings: Settings) -> Settings:
    return dataclasses.replace(settings, require_setup_token=True, public_ip="203.0.113.7",
                               edge_sites_dir="/edge/sites")  # fmt: skip


@pytest.fixture
def server(fresh: Settings, mailer: CaptureMailer) -> Iterator[tuple[TestClient, list[str]]]:
    app = create_app(fresh, mailer=mailer)
    loads: list[str] = []
    app.state.site_writer = loads.append
    app.state.resolver = lambda domain: {"203.0.113.7"} if domain == "studio.acme.example" else set()
    with TestClient(app) as client:
        yield client, loads


def token_of(settings: Settings) -> str:
    return (settings.hub_dir / "setup-token").read_text().strip()


def test_fresh_server_needs_the_setup_code(server: tuple[TestClient, list[str]], fresh: Settings) -> None:
    client, _ = server
    path = fresh.hub_dir / "setup-token"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert client.get("/_hub/setup/state").json()["token_required"] is True
    assert client.post("/_hub/setup/token", json={"token": "wrong"}).status_code == 403
    assert client.post("/_hub/setup/token", json={"token": token_of(fresh).upper()}).status_code == 204
    assert client.post("/_hub/setup", json=OWNER).status_code == 403  # no code, no account
    assert client.post("/_hub/setup", json={**OWNER, "token": "wrong"}).status_code == 403
    response = client.post("/_hub/setup", json={**OWNER, "token": token_of(fresh)})
    assert response.status_code == 200
    # The code has done its job.
    assert not path.exists()
    assert client.get("/_hub/setup/state").json()["token_required"] is False
    assert client.post("/_hub/setup/token", json={"token": ""}).status_code == 404


def test_domain_dns_check_and_switch(server: tuple[TestClient, list[str]], fresh: Settings) -> None:
    client, loads = server
    token = token_of(fresh)
    assert client.post("/_hub/setup/dns", json={"token": token, "domain": "not a domain"}).status_code == 422
    waiting = client.post("/_hub/setup/dns", json={"token": token, "domain": "other.acme.example"}).json()
    assert waiting["ok"] is False and waiting["record"] == {
        "type": "A", "name": "other.acme.example", "value": "203.0.113.7"}  # fmt: skip
    ready = client.post(
        "/_hub/setup/dns", json={"token": token, "domain": "https://Studio.Acme.example/"}
    ).json()
    assert ready == {**ready, "domain": "studio.acme.example", "ok": True, "found": ["203.0.113.7"]}
    assert (
        client.post("/_hub/setup/domain", json={"token": token, "domain": "other.acme.example"}).status_code
        == 409
    )
    switched = client.post(
        "/_hub/setup/domain", json={"token": token, "domain": "studio.acme.example"}
    ).json()
    assert switched == {"next_url": "https://studio.acme.example/", "restarting": False}
    saved = fresh.settings_file.read_text()
    assert (
        "STUDIOHUB_BASE_URL=https://studio.acme.example" in saved
        and "STUDIOHUB_CADDY_SITE=studio.acme.example" in saved
    )
    assert stat.S_IMODE(fresh.settings_file.stat().st_mode) == 0o600
    assert loads and "\nstudio.acme.example {\n\timport studio studiohub" in loads[-1]
    assert "http://203.0.113.7 {\n\tredir https://studio.acme.example{uri} 308" in loads[-1]


def test_a_refused_address_changes_nothing(server: tuple[TestClient, list[str]], fresh: Settings) -> None:
    client, _ = server

    def refuse(text: str) -> None:
        raise EdgeRefused("Caddy refused the new configuration (validate): ambiguous site definition")

    client.app.state.site_writer = refuse  # type: ignore[attr-defined]
    body = {"token": token_of(fresh), "domain": "studio.acme.example"}
    answer = client.post("/_hub/setup/domain", json=body)
    assert answer.status_code == 502 and "ambiguous site definition" in answer.json()["detail"]
    assert not fresh.settings_file.exists()  # still at the old address


def test_email_settings_are_tested_before_saving(
    server: tuple[TestClient, list[str]], fresh: Settings
) -> None:
    client, _ = server
    headers = {
        "X-CSRF-Token": client.post("/_hub/setup", json={**OWNER, "token": token_of(fresh)}).json()[
            "csrf_token"
        ]
    }
    sent: list[Email] = []

    class Works:
        def __init__(self, s: Settings) -> None:
            self.s = s

        def send(self, email: Email) -> None:
            if self.s.smtp_password != "right":
                raise ConnectionRefusedError("535 authentication failed")
            sent.append(email)

    client.app.state.smtp_factory = Works  # type: ignore[attr-defined]
    body = {
        "host": "smtp.example.com",
        "port": 587,
        "security": "starttls",
        "username": "studio",
        "password": "wrong",
        "mail_from": "Acme <hi@acme.example>",
        "send_test_to": "ada@example.com",
    }
    failed = client.post("/_hub/setup/email", json=body, headers=headers)
    assert failed.status_code == 422 and "535" in failed.json()["detail"]
    assert not fresh.settings_file.exists()
    assert client.post("/_hub/setup/email", json={**body, "password": "right"}, headers=headers).json()[
        "saved"
    ]
    assert sent[0].to == "ada@example.com"
    saved = fresh.settings_file.read_text()
    assert "STUDIOHUB_SMTP_HOST=smtp.example.com" in saved and "STUDIOHUB_SMTP_PASSWORD=right" in saved


def test_saved_settings_override_the_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "settings.env"
    save_settings(path, {"STUDIOHUB_BASE_URL": "https://a.example"})
    save_settings(path, {"STUDIOHUB_SMTP_HOST": "smtp.a.example"})
    monkeypatch.setenv("STUDIOHUB_BASE_URL", "http://localhost:8090")
    monkeypatch.setenv("STUDIOHUB_DATA_DIR", str(tmp_path))
    (tmp_path / "_hub").mkdir()
    path.replace(tmp_path / "_hub" / "settings.env")
    loaded = Settings.from_env()
    assert loaded.base_url == "https://a.example" and loaded.smtp_host == "smtp.a.example"
    _overlay(tmp_path / "missing.env")  # no file, no problem


def test_only_the_unfinished_setup_page_may_check_other_addresses(
    tmp_path: Path, fresh: Settings, mailer: CaptureMailer
) -> None:
    web = tmp_path / "built"
    web.mkdir()
    (web / "index.html").write_text("<!doctype html><script>1</script>")
    app = create_app(dataclasses.replace(fresh, web_dir=web), mailer=mailer)
    with TestClient(app) as client:
        before = client.get("/").headers["content-security-policy"]
        assert "connect-src 'self' https:" in before
        client.post("/_hub/setup", json={**OWNER, "token": token_of(fresh)}).raise_for_status()
        after = client.get("/").headers["content-security-policy"]
        assert "connect-src 'self';" in after
