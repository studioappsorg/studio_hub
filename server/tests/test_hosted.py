"""Iteration 6: many accounts on one hub, each at its own subdomain."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from studiohub import apps
from studiohub.app import create_app
from studiohub.config import Settings
from studiohub.db import connect, migrate, transaction
from tests.conftest import MAIL_MANIFEST, CaptureMailer

APEX = "http://studio.test:8000"


@pytest.fixture
def hosted(tmp_path: Path) -> Settings:
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("<!doctype html><title>StudioHub</title>")
    settings = Settings(data_dir=tmp_path / "data", web_dir=web, base_url=APEX, hosted=True, run_jobs=False)
    migrate(settings)
    conn = connect(settings.database_path)
    with transaction(conn):
        apps.register(conn, apps.Manifest.model_validate(MAIL_MANIFEST), "http://127.0.0.1:9001")
    conn.close()
    return settings


@pytest.fixture
def hub(hosted: Settings, mailer: CaptureMailer) -> Iterator[TestClient]:
    with TestClient(create_app(hosted, mailer=mailer), base_url=APEX) as client:
        yield client


def at(hub: TestClient, account: str) -> TestClient:
    """A browser on one account's address (its own cookie jar)."""
    return TestClient(hub.app, base_url=f"http://{account}.studio.test:8000")


SIGNUP = {"business_name": "Acme Bakery", "username": "acme", "name": "Ada", "email": "ada@acme.example"}


def sign_up(hub: TestClient, mailer: CaptureMailer, **changes: str) -> TestClient:
    body = {**SIGNUP, **changes}
    assert hub.post("/_hub/signup", json=body).status_code == 202
    browser = at(hub, body["username"])
    path = mailer.last_link(body["email"])
    assert path.startswith("/invite/")
    response = browser.post(
        f"/_hub/links/{path.rsplit('/', 1)[1]}", json={"password": "a good long password"}
    )
    assert response.status_code == 200, response.text
    return browser


def test_signup_page_lives_on_the_bare_domain(hub: TestClient) -> None:
    info = hub.get("/_hub/session").json()
    assert info["mode"] == "hosted" and info["signup"] is True and info["setup_required"] is False
    assert at(hub, "acme").get("/_hub/session").json()["signup"] is False
    assert at(hub, "acme").post("/_hub/signup", json=SIGNUP).status_code == 404
    assert hub.post("/_hub/setup", json={**SIGNUP, "password": "x" * 12}).status_code == 404


def test_signup_emails_a_link_to_the_new_address(hub: TestClient, mailer: CaptureMailer) -> None:
    response = hub.post("/_hub/signup", json=SIGNUP)
    assert response.json() == {"status": "check-your-email", "email": "ada@acme.example"}
    email = mailer.sent[-1]
    assert email.subject == "Finish setting up Acme Bakery on Studio Apps"
    assert "http://acme.studio.test:8000/invite/" in email.text
    # Not signed in anywhere until the email's link is used.
    assert at(hub, "acme").get("/_hub/session").json()["user"] is None


def test_new_owner_lands_signed_in_with_every_app(hub: TestClient, mailer: CaptureMailer) -> None:
    browser = sign_up(hub, mailer)
    session = browser.get("/_hub/session").json()
    assert session["account"]["username"] == "acme" and session["user"]["role"] == "owner"
    assert [a["slug"] for a in browser.get("/_hub/me/apps").json()["data"]] == ["mail"]
    assert browser.get("/_hub/me/apps").json()["data"][0]["role"] == "Owner"


def test_signup_rules(hub: TestClient, mailer: CaptureMailer) -> None:
    sign_up(hub, mailer)
    assert hub.post("/_hub/signup", json={**SIGNUP, "email": "x@y.example"}).status_code == 409
    assert hub.post("/_hub/signup", json={**SIGNUP, "username": "www"}).status_code == 422
    assert hub.post("/_hub/signup", json={**SIGNUP, "username": "mail"}).status_code == 422
    sent = len(mailer.sent)
    bot = hub.post("/_hub/signup", json={**SIGNUP, "username": "spammy", "website": "http://spam"})
    assert bot.status_code == 202 and len(mailer.sent) == sent
    assert at(hub, "spammy").get("/_hub/session").json()["account"] is None


def test_signups_are_throttled(hub: TestClient, mailer: CaptureMailer) -> None:
    codes = [
        hub.post(
            "/_hub/signup", json={**SIGNUP, "username": f"shop-{i}", "email": f"o{i}@x.example"}
        ).status_code
        for i in range(7)
    ]
    assert codes[:5] == [202] * 5 and codes[5:] == [429, 429]


def test_accounts_are_kept_apart(hub: TestClient, mailer: CaptureMailer) -> None:
    acme = sign_up(hub, mailer)
    globex = sign_up(hub, mailer, business_name="Globex", username="globex", email="gil@globex.example")
    assert acme.get("/_hub/session").json()["account"]["username"] == "acme"
    assert globex.get("/_hub/session").json()["account"]["username"] == "globex"
    assert [u["email"] for u in acme.get("/_hub/users").json()["data"]] == ["ada@acme.example"]

    # The session cookie is host-only: Acme's browser has nothing for Globex's address.
    stolen = acme.cookies.get("studio_session")
    assert stolen
    intruder = at(hub, "globex")
    intruder.cookies.set("studio_session", stolen, domain="globex.studio.test")
    assert intruder.get("/_hub/session").json()["user"] is None
    assert intruder.get("/_hub/users").status_code == 401

    # Same at the gateway: Acme's cookie on Globex's MailStudio is sent to sign in.
    sent = {"X-Forwarded-Method": "GET", "X-Forwarded-Uri": "/mail/", "Accept": "text/html",
            "X-Forwarded-Host": "globex.studio.test"}  # fmt: skip
    check = hub.get("/_hub/auth", headers=sent, cookies={"studio_session": stolen}, follow_redirects=False)
    assert check.status_code == 302
    own = {**sent, "X-Forwarded-Host": "acme.studio.test"}
    allowed = hub.get("/_hub/auth", headers=own, cookies={"studio_session": stolen}, follow_redirects=False)
    assert allowed.status_code == 200 and allowed.headers["x-studio-account"] == "acme"


def test_unknown_subdomain_has_no_account(hub: TestClient) -> None:
    info = at(hub, "nobody").get("/_hub/session").json()
    assert info["account"] is None and info["signup"] is False
    assert (
        at(hub, "nobody").post("/_hub/login", json={"email": "a@b.example", "password": "x" * 12}).status_code
        == 409
    )
