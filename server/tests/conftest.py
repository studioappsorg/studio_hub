from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from studiohub import apps
from studiohub.app import create_app
from studiohub.config import Settings
from studiohub.db import connect, transaction
from studiohub.mailer import Email


class CaptureMailer:
    def __init__(self) -> None:
        self.sent: list[Email] = []

    def send(self, email: Email) -> None:
        self.sent.append(email)

    def last_link(self, to: str) -> str:
        """The path of the newest link emailed to `to`, e.g. /invite/abc."""
        for email in reversed(self.sent):
            if email.to == to:
                match = re.search(r"https?://[^/\s]+(/\S+)", email.text)
                assert match, email.text
                return match.group(1)
        raise AssertionError(f"No email to {to}")


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("<!doctype html><title>StudioHub</title><div id=app></div>")
    return Settings(data_dir=tmp_path / "data", web_dir=web, run_jobs=False)


@pytest.fixture
def mailer() -> CaptureMailer:
    return CaptureMailer()


@pytest.fixture
def client(settings: Settings, mailer: CaptureMailer) -> Iterator[TestClient]:
    with TestClient(create_app(settings, mailer=mailer)) as test_client:
        yield test_client


OWNER = {
    "business_name": "Acme Bakery",
    "username": "acme-bakery",
    "name": "Ada Owner",
    "email": "ada@example.com",
    "password": "correct horse battery",
}

MAIL_MANIFEST = {
    "slug": "mail",
    "name": "MailStudio",
    "version": "0.9.0",
    "contract": 1,
    "roles": [
        {"id": "owner", "name": "Owner"},
        {"id": "editor", "name": "Editor"},
        {"id": "viewer", "name": "Viewer"},
    ],
    "default_role": "viewer",
    "port": 8080,
}

LEDGER_MANIFEST = {
    "slug": "ledger",
    "name": "LedgerStudio",
    "roles": [{"id": "owner", "name": "Owner"}, {"id": "user", "name": "User"}],
    "default_role": "user",
}


@pytest.fixture
def owner(client: TestClient) -> dict[str, str]:
    """Set up the account; returns headers carrying the owner's CSRF token (the cookie is in the client)."""
    response = client.post("/_hub/setup", json=OWNER)
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["csrf_token"]}


@pytest.fixture
def with_apps(owner: dict[str, str], settings: Settings) -> dict[str, str]:
    """MailStudio and LedgerStudio registered and on for the account. Returns owner headers."""
    conn = connect(settings.database_path)
    with transaction(conn):
        account = conn.execute("SELECT id FROM accounts").fetchone()["id"]
        for manifest, upstream in (
            (MAIL_MANIFEST, "http://127.0.0.1:9001"),
            (LEDGER_MANIFEST, "http://127.0.0.1:9002"),
        ):
            app_id = apps.register(conn, apps.Manifest.model_validate(manifest), upstream)
            apps.enable(conn, account, app_id)
    conn.close()
    return owner


def sign_in(client: TestClient, email: str, password: str) -> dict[str, str]:
    client.cookies.clear()
    response = client.post("/_hub/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["csrf_token"]}


def accept_invite(client: TestClient, mailer: CaptureMailer, email: str, password: str) -> dict[str, str]:
    client.cookies.clear()
    token = mailer.last_link(email).rsplit("/", 1)[1]
    response = client.post(f"/_hub/links/{token}", json={"password": password})
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["csrf_token"]}
