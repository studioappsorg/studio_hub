"""Iteration 9: the security pass."""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from studiohub import keys
from studiohub.app import create_app
from studiohub.config import Settings
from studiohub.db import connect, transaction
from studiohub.mailer import Email
from tests.conftest import OWNER, CaptureMailer, accept_invite


def test_security_headers_everywhere(client: TestClient) -> None:
    for path in ("/", "/_hub/health", "/_hub/session", "/_hub/nope"):
        headers = client.get(path).headers
        assert headers["x-content-type-options"] == "nosniff", path
        assert headers["x-frame-options"] == "DENY", path
        assert headers["referrer-policy"] == "same-origin", path


def test_pages_have_a_strict_policy(client: TestClient, settings: Settings) -> None:
    (settings.web_dir / "index.html").write_text("<!doctype html><script>var t=1;</script><div id=app></div>")
    page = client.get("/account")
    csp = page.headers["content-security-policy"]
    nonce = csp.split("'nonce-")[1].split("'")[0]
    assert f'<script nonce="{nonce}">' in page.text
    assert "frame-ancestors 'none'" in csp and "object-src 'none'" in csp
    assert page.headers["x-frame-options"] == "DENY"
    # The bar shows these two in a box over an app, so only pages at this address may frame them.
    for path in ("/me", "/me/appearance"):
        boxed = client.get(path).headers
        assert "frame-ancestors 'self'" in boxed["content-security-policy"], path
        assert boxed["x-frame-options"] == "SAMEORIGIN", path
    assert client.get("/menu").headers["x-frame-options"] == "DENY"
    assert client.get("/account").headers["content-security-policy"] != csp  # a new nonce each time


def test_only_json_bodies_are_accepted(client: TestClient, owner: dict[str, str]) -> None:
    """So a form on another website can't drive the API, even without the CSRF check."""
    client.cookies.clear()
    body = '{"email": "ada@example.com", "password": "correct horse battery"}'
    for kind in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data"):
        assert client.post("/_hub/login", content=body, headers={"Content-Type": kind}).status_code == 422


def test_signing_keys_rotate(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path, key_max_age_days=90)
    first = keys.ensure_signing_key(settings)
    assert abs(keys.created_at(first.kid) - datetime.now(UTC)) < timedelta(seconds=5)
    assert keys.rotate(settings) is None  # still young
    later = datetime.now(UTC) + timedelta(days=91)
    second = keys.rotate(settings, now=later)
    assert second is not None and keys.signing_keys(settings)[0].kid == second.kid
    assert [k.kid for k in keys.signing_keys(settings)] == [
        second.kid,
        first.kid,
    ]  # the old one stays published
    # Make a third much later: the first goes once it's twice the age, the newest two always stay.
    third = keys.rotate(settings, now=later + timedelta(days=200))
    assert third is not None
    assert [k.kid for k in keys.signing_keys(settings)] == [third.kid, second.kid]


def test_jwks_publishes_every_kept_key(client: TestClient, settings: Settings) -> None:
    keys.rotate(settings, now=datetime.now(UTC) + timedelta(days=91))
    published = client.get("/.well-known/jwks.json").json()["keys"]
    assert len(published) == 2 and all(k["crv"] == "Ed25519" for k in published)


def test_owner_hands_over(client: TestClient, owner: dict[str, str], mailer: CaptureMailer) -> None:
    cy = client.post("/_hub/users", json={"email": "cy@example.com", "role": "admin"}, headers=owner).json()
    dee = client.post("/_hub/users", json={"email": "dee@example.com"}, headers=owner).json()
    url = "/_hub/account/owner"
    assert client.post(url, json={"user_id": cy["id"], "password": "nope"}, headers=owner).status_code == 422
    assert (
        client.post(url, json={"user_id": cy["id"], "password": OWNER["password"]}, headers=owner).status_code
        == 409
    )
    accept_invite(client, mailer, "cy@example.com", "cy's good password")
    from tests.conftest import sign_in

    owner = sign_in(client, OWNER["email"], OWNER["password"])
    assert (
        client.post(
            url, json={"user_id": dee["id"], "password": OWNER["password"]}, headers=owner
        ).status_code
        == 409
    )
    assert (
        client.post(url, json={"user_id": cy["id"], "password": OWNER["password"]}, headers=owner).status_code
        == 200
    )
    roles = {u["email"]: u["role"] for u in client.get("/_hub/users").json()["data"]}
    assert roles == {"ada@example.com": "admin", "cy@example.com": "owner", "dee@example.com": "user"}


@pytest.fixture
def support_client(settings: Settings, mailer: CaptureMailer) -> Iterator[TestClient]:
    with TestClient(
        create_app(dataclasses.replace(settings, support_email="help@getstudioapps.com"), mailer=mailer)
    ) as c:
        yield c


def test_support_access(client: TestClient, owner: dict[str, str], support_client: TestClient,
                        mailer: CaptureMailer) -> None:  # fmt: skip
    assert client.get("/_hub/support").status_code == 404  # not offered without a support address
    support_client.cookies.update(client.cookies)
    assert support_client.get("/_hub/support").json() == {
        "email": "help@getstudioapps.com",
        "enabled": False,
        "status": None,
    }
    on = support_client.post("/_hub/support", headers=owner).json()
    assert on["enabled"] and on["status"] == "invited"
    assert mailer.sent[-1].to == "help@getstudioapps.com"
    users = {u["email"]: u for u in support_client.get("/_hub/users").json()["data"]}
    assert users["help@getstudioapps.com"]["role"] == "admin"
    assert support_client.delete("/_hub/support", headers=owner).json()["enabled"] is False


def test_status_for_monitoring(settings: Settings, mailer: CaptureMailer) -> None:
    watched = dataclasses.replace(settings, status_token="s3cret")
    with TestClient(create_app(watched, mailer=mailer)) as client:
        assert client.get("/_hub/status").status_code == 401
        assert client.get("/_hub/status", headers={"Authorization": "Bearer nope"}).status_code == 401
        status = client.get("/_hub/status", headers={"Authorization": "Bearer s3cret"}).json()
        assert status["ok"] is True and status["jobs"] == {"waiting": 0, "failed": 0}


class BrokenMailer(CaptureMailer):
    def send(self, email: Email) -> None:
        raise ConnectionRefusedError("mail server down")


def test_email_failures_dont_break_anything(settings: Settings) -> None:
    watched = dataclasses.replace(settings, status_token="s3cret")
    with TestClient(create_app(watched, mailer=BrokenMailer())) as client:
        headers = {"X-CSRF-Token": client.post("/_hub/setup", json=OWNER).json()["csrf_token"]}
        invited = client.post("/_hub/users", json={"email": "bo@example.com"}, headers=headers)
        assert invited.status_code == 201
        assert invited.json()["email_problem"].startswith("The email couldn't be sent")
        resend = client.post(f"/_hub/users/{invited.json()['id']}/invite", headers=headers)
        assert resend.status_code == 502
        client.cookies.clear()
        assert client.post("/_hub/password/forgot", json={"email": "ada@example.com"}).status_code == 204
        status = client.get("/_hub/status", headers={"Authorization": "Bearer s3cret"}).json()
        assert status["ok"] is False and status["email"]["failed"] == 3
        assert "mail server down" in status["email"]["last_error"]


def test_failed_jobs_show_in_status(settings: Settings, mailer: CaptureMailer) -> None:
    watched = dataclasses.replace(settings, status_token="s3cret")
    with TestClient(create_app(watched, mailer=mailer)) as client:
        client.post("/_hub/setup", json=OWNER)
        conn = connect(watched.database_path)
        from studiohub import apps
        from tests.conftest import MAIL_MANIFEST

        with transaction(conn):
            app_id = apps.register(conn, apps.Manifest.model_validate(MAIL_MANIFEST), "http://x")
            account = conn.execute("SELECT id FROM accounts").fetchone()["id"]
            apps.enable(conn, account, app_id)
            conn.execute("UPDATE jobs SET status = 'failed'")
        conn.close()
        status = client.get("/_hub/status", headers={"Authorization": "Bearer s3cret"}).json()
        assert status["ok"] is False and status["jobs"]["failed"] == 2


def test_signup_can_live_off_the_bare_domain(tmp_path: Path, mailer: CaptureMailer) -> None:
    """So getstudioapps.com can stay the WordPress site, with signup at start.getstudioapps.com."""
    settings = Settings(data_dir=tmp_path / "d", base_url="http://studio.test:8000", hosted=True,
                        signup_host="start.studio.test", run_jobs=False)  # fmt: skip
    app = create_app(settings, mailer=mailer)
    with TestClient(app, base_url="http://start.studio.test:8000") as start:
        assert start.get("/_hub/session").json()["signup"] is True
        body = {"business_name": "Acme", "username": "acme", "name": "Ada", "email": "a@acme.example"}
        assert start.post("/_hub/signup", json=body).status_code == 202
        assert (
            start.post("/_hub/signup", json={**body, "username": "start", "email": "x@y.example"}).status_code
            == 422
        )
    with TestClient(app, base_url="http://studio.test:8000") as apex:
        assert apex.get("/_hub/session").json()["signup"] is False
