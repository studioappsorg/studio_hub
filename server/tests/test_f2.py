"""Iteration F2: the business's details held by the hub, sent to apps, and one way to send email."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from studioapps.mail import MailError, Message

from studiohub import apps, jobs
from studiohub.config import Settings
from studiohub.db import connect, transaction
from tests.conftest import OWNER, CaptureMailer, accept_invite, sign_in
from tests.test_sync import FakeApp

CAMPAIGN = {
    "slug": "mail",
    "name": "Campaign",
    "version": "0.11.0",
    "contract": 2,
    "roles": [{"id": "owner", "name": "Owner"}, {"id": "user", "name": "User"}],
    "default_role": "user",
    "uses_settings": ["profile", "branding", "regional", "sending", "roles"],
    "actions": [{"id": "notifications.send", "name": "Send a notification"}],
}
LEDGER = {
    "slug": "ledger",
    "name": "Ledger",
    "version": "0.11.0",
    "contract": 2,
    "roles": [
        {"id": "owner", "name": "Owner"},
        {"id": "bookkeeper", "name": "Bookkeeper"},
        {"id": "accountant", "name": "Accountant"},
    ],
    "default_role": "bookkeeper",
    "uses_settings": ["profile", "branding", "regional", "tax", "sending", "roles"],
}
PROFILE = {
    "business_name": "Acme Bakery Pty Ltd",
    "trading_name": "Acme Bakery",
    "email": "hello@acme.example",
    "address": {"line1": "1 Hay St", "city": "Perth", "region": "WA", "postcode": "6000", "country": "au"},
}
SMTP = {
    "method": "smtp",
    "from_name": "Acme Bakery",
    "from_email": "hello@acme.example",
    "smtp": {"host": "smtp.example.com", "port": 587, "username": "acme", "password": "s3cret"},
}


class Apps:
    """Campaign and Ledger as fakes, routed by address."""

    def __init__(self, client: TestClient) -> None:
        self.mail = FakeApp(client, "mail")
        self.ledger = FakeApp(client, "ledger")
        self.offers: dict[str, dict[str, Any]] = {"mail": {}, "ledger": {}}

    def __call__(
        self, method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        fake = self.mail if "9001" in url else self.ledger
        if method == "GET" and url.endswith("/settings"):
            fake(method, url, headers, body)
            return 200, json.dumps({"settings": self.offers[fake.audience]}).encode()
        if "/actions/" in url:
            assert headers.get("Idempotency-Key", "").startswith("mail_")
        return fake(method, url, headers, body)


def _setup(settings: Settings, ledger_on: bool = True) -> dict[str, str]:
    """Register both apps and turn them on. Returns {slug: credential}."""
    conn = connect(settings.database_path)
    creds = {}
    with transaction(conn):
        account = conn.execute("SELECT id FROM accounts").fetchone()["id"]
        for manifest, upstream in ((CAMPAIGN, "http://127.0.0.1:9001"), (LEDGER, "http://127.0.0.1:9002")):
            app_id = apps.register(conn, apps.Manifest.model_validate(manifest), upstream)
            creds[manifest["slug"]] = apps.new_credential(conn, app_id)
            if manifest is CAMPAIGN or ledger_on:
                apps.enable(conn, account, app_id)
    conn.close()
    return creds


@pytest.fixture
def fakes(client: TestClient, owner: dict[str, str]) -> Apps:
    return Apps(client)


def run(settings: Settings, fakes: Apps, moment: datetime | None = None, **kw: Any) -> None:
    jobs.JobRunner(settings, fakes, **kw).tick(moment)


def _settings_calls(fake: FakeApp) -> list[tuple[str, str, Any]]:
    return [c for c in fake.take() if c[1].endswith("/settings")]


# --------------------------------------------------------------------------- Business screens


def test_owner_fills_in_the_business_and_secrets_never_come_back(
    client: TestClient, owner: dict[str, str]
) -> None:
    view = client.get("/_hub/account/settings", headers=owner).json()
    assert view["sections"]["profile"]["set"] is False
    assert view["sections"]["sending"]["can_edit"] is True

    r = client.put("/_hub/account/settings/profile", json=PROFILE, headers=owner)
    assert r.status_code == 200, r.text
    profile = r.json()["sections"]["profile"]
    assert profile["set"] and profile["value"]["address"]["country"] == "AU"

    sending = client.put("/_hub/account/settings/sending", json=SMTP, headers=owner).json()
    shown = sending["sections"]["sending"]["value"]["smtp"]
    assert shown["password"] == "" and shown["password_set"] is True
    assert sending["sending_ready"] is True

    # Saving the screen as shown (password blank) keeps the saved one.
    again = {**SMTP, "from_name": "Acme", "smtp": {**SMTP["smtp"], "password": ""}}
    client.put("/_hub/account/settings/sending", json=again, headers=owner)
    conn = connect(client.app.state.settings.database_path)  # type: ignore[attr-defined]
    stored = json.loads(
        conn.execute("SELECT value FROM account_settings WHERE section = 'sending'").fetchone()[0]
    )
    assert stored["smtp"]["password"] == "s3cret" and stored["from_name"] == "Acme"

    bad = client.put("/_hub/account/settings/regional", json={"time_zone": "Mars/Base"}, headers=owner)
    assert bad.status_code == 422
    assert bad.json()["errors"][0]["location"] == "time_zone"

    history = client.get("/_hub/history", params={"kind": "settings"}, headers=owner).json()["data"]
    assert [e["summary"] for e in history][:2] == ["Changed sending email", "Changed sending email"]
    assert all("s3cret" not in json.dumps(e) for e in history)


def test_admins_change_only_the_areas_the_owner_allows(
    client: TestClient, owner: dict[str, str], mailer: CaptureMailer
) -> None:
    client.post("/_hub/users", json={"email": "ann@example.com", "role": "admin"}, headers=owner)
    client.post("/_hub/users", json={"email": "uma@example.com", "role": "user"}, headers=owner)
    accept_invite(client, mailer, "uma@example.com", "uma's good password")
    uma = sign_in(client, "uma@example.com", "uma's good password")
    assert client.get("/_hub/account/settings", headers=uma).status_code == 403

    accept_invite(client, mailer, "ann@example.com", "ann's good password")
    ann = sign_in(client, "ann@example.com", "ann's good password")
    view = client.get("/_hub/account/settings", headers=ann).json()
    assert view["sections"]["profile"]["can_edit"] and not view["sections"]["tax"]["can_edit"]
    assert client.put("/_hub/account/settings/profile", json=PROFILE, headers=ann).status_code == 200
    refused = client.put("/_hub/account/settings/tax", json={"tax_name": "GST"}, headers=ann)
    assert refused.status_code == 403 and refused.json()["detail"] == f"Ask {OWNER['name']}."
    assert client.put("/_hub/account/settings-admins", json={"tax": True}, headers=ann).status_code == 403

    owner = sign_in(client, OWNER["email"], OWNER["password"])
    client.put("/_hub/account/settings-admins", json={"tax": True}, headers=owner)
    ann = sign_in(client, "ann@example.com", "ann's good password")
    assert client.put("/_hub/account/settings/tax", json={"tax_name": "GST"}, headers=ann).status_code == 200


def test_country_defaults(client: TestClient, owner: dict[str, str]) -> None:
    found = client.get("/_hub/account/settings/defaults/nz", headers=owner).json()
    assert found["regional"]["currency"] == "NZD" and found["tax"]["default_rate"] == "15"


def test_role_names_keep_owner_and_drop_defaults(
    client: TestClient, owner: dict[str, str], settings: Settings
) -> None:
    _setup(settings)
    names = {
        "names": {"ledger": {"bookkeeper": "Books", "accountant": "Accountant"}, "_hub": {"user": "Staff"}}
    }
    saved = client.put("/_hub/account/settings/roles", json=names, headers=owner).json()
    assert saved["sections"]["roles"]["value"]["names"] == {
        "ledger": {"bookkeeper": "Books"},  # Accountant is the default, so it isn't kept
        "_hub": {"user": "Staff"},
    }
    for bad in ({"ledger": {"owner": "Boss"}}, {"ledger": {"cashier": "Till"}}, {"pages": {"user": "X"}}):
        assert (
            client.put("/_hub/account/settings/roles", json={"names": bad}, headers=owner).status_code == 422
        )
    apps_listed = [a["slug"] for a in saved["role_apps"]]
    assert apps_listed[0] == "_hub" and {"mail", "ledger"} <= set(apps_listed)


# --------------------------------------------------------------------------- push, pull and joining


def test_changes_reach_the_apps_that_use_them(client: TestClient, settings: Settings, fakes: Apps) -> None:
    _setup(settings)
    run(settings, fakes)  # provisioning, and the offers (both apps had nothing)
    fakes.mail.take(), fakes.ledger.take()

    owner = {"X-CSRF-Token": client.get("/_hub/session").json()["csrf_token"]}
    client.put("/_hub/account/settings/profile", json=PROFILE, headers=owner)
    client.put("/_hub/account/settings/sending", json=SMTP, headers=owner)
    client.put("/_hub/account/settings/tax", json={"tax_name": "GST", "registered": True}, headers=owner)
    client.put("/_hub/account/settings/website", json={"origins": ["https://acme.example"]}, headers=owner)
    run(settings, fakes)

    [(method, path, doc)] = _settings_calls(fakes.mail)
    assert (method, path) == ("PUT", "/_studio/accounts/acme-bakery/settings")
    assert doc["version"] == 4 and doc["mail_through_hub"] is True
    assert set(doc["settings"]) == {"profile", "sending"}  # no tax or website: Campaign didn't ask
    assert doc["settings"]["sending"]["smtp"]["password"] == "s3cret"  # Campaign does its own bulk sending

    [(_, _, ledger_doc)] = _settings_calls(fakes.ledger)
    assert set(ledger_doc["settings"]) == {"profile", "sending", "tax"}
    assert ledger_doc["settings"]["sending"]["smtp"]["password"] == ""  # Ledger sends through the hub
    assert ledger_doc["settings"]["sending"]["smtp"]["password_set"] is True


def test_a_change_made_while_one_is_being_sent_still_arrives(
    client: TestClient, settings: Settings, fakes: Apps
) -> None:
    """The job being sent has already read what to send: a change made meanwhile gets its own."""
    _setup(settings, ledger_on=False)
    run(settings, fakes)
    fakes.mail.take()
    owner = {"X-CSRF-Token": client.get("/_hub/session").json()["csrf_token"]}
    client.put("/_hub/account/settings/profile", json=PROFILE, headers=owner)

    def meanwhile(method: str, url: str, headers: dict[str, str], body: bytes | None) -> tuple[int, bytes]:
        if method == "PUT" and url.endswith("/settings") and not hasattr(meanwhile, "done"):
            meanwhile.done = True  # type: ignore[attr-defined]
            zone = {"time_zone": "Australia/Sydney", "date_format": "dmy"}
            client.put("/_hub/account/settings/regional", json=zone, headers=owner).raise_for_status()
        return fakes(method, url, headers, body)

    jobs.JobRunner(settings, meanwhile).tick()
    run(settings, fakes)
    calls = _settings_calls(fakes.mail)
    assert len(calls) == 2
    assert calls[-1][2]["settings"]["regional"]["time_zone"] == "Australia/Sydney"


def test_an_app_that_was_offline_catches_up(client: TestClient, settings: Settings, fakes: Apps) -> None:
    creds = _setup(settings)
    owner = {"X-CSRF-Token": client.get("/_hub/session").json()["csrf_token"]}
    client.put("/_hub/account/settings/profile", json=PROFILE, headers=owner)

    ask = lambda v=None: client.get(  # noqa: E731
        "/_hub/api/apps/ledger/accounts/acme-bakery/settings",
        params={"version": v} if v is not None else {},
        headers={"Authorization": f"Bearer {creds['ledger']}"},
    )
    first = ask().json()
    assert first["changed"] and first["settings"]["profile"]["trading_name"] == "Acme Bakery"
    assert ask(first["version"]).json() == {"version": first["version"], "changed": False}
    assert client.get("/_hub/api/apps/ledger/accounts/acme-bakery/settings").status_code == 401


def test_joining_offers_the_apps_details_side_by_side(
    client: TestClient, settings: Settings, fakes: Apps
) -> None:
    owner = {"X-CSRF-Token": client.get("/_hub/session").json()["csrf_token"]}
    client.put("/_hub/account/settings/profile", json=PROFILE, headers=owner)
    fakes.offers["ledger"] = {
        "profile": {**PROFILE, "business_name": "Acme Bakery Trust", "phone": "08 9000 0000"},
        "tax": {"tax_name": "GST", "registration_label": "ABN", "registration_number": "51 824 753 556"},
        "website": {"address": "https://not-declared.example"},  # Ledger doesn't use this: ignored
    }
    _setup(settings)
    run(settings, fakes)
    ledger_calls = [c[:2] for c in fakes.ledger.take()]
    assert ("GET", "/_studio/accounts/acme-bakery/settings") in ledger_calls
    # The hub's values went out only after it heard the app's.
    assert ledger_calls.index(("GET", "/_studio/accounts/acme-bakery/settings")) < ledger_calls.index(
        ("PUT", "/_studio/accounts/acme-bakery/settings")
    )

    attention = client.get("/_hub/me/attention", headers=owner).json()["items"]
    assert any(
        i["key"] == "settings-offers" and i["title"] == "Ledger has business details to share"
        for i in attention
    )

    [offer] = client.get("/_hub/account/settings/offers", headers=owner).json()["data"]
    by_section = {s["section"]: s for s in offer["sections"]}
    assert set(by_section) == {"profile", "tax"}
    assert by_section["tax"]["hub_empty"] is True
    diff = {f["path"]: (f["hub"], f["app"]) for f in by_section["profile"]["fields"]}
    assert diff == {
        "business_name": ("Acme Bakery Pty Ltd", "Acme Bakery Trust"),
        "phone": ("", "08 9000 0000"),
    }

    # Nothing changed yet.
    assert client.get("/_hub/account/settings", headers=owner).json()["sections"]["tax"]["set"] is False
    used = client.post(
        f"/_hub/account/settings/offers/{offer['id']}",
        json={"use": ["profile.phone", "tax.tax_name", "tax.registration_label", "tax.registration_number"]},
        headers=owner,
    )
    assert used.status_code == 200, used.text
    assert used.json() == {"data": [], "changed": ["profile", "tax"]}
    view = client.get("/_hub/account/settings", headers=owner).json()["sections"]
    assert view["profile"]["value"]["business_name"] == "Acme Bakery Pty Ltd"  # kept the hub's
    assert view["profile"]["value"]["phone"] == "08 9000 0000"
    assert view["tax"]["value"]["registration_number"] == "51 824 753 556"
    again = client.post(f"/_hub/account/settings/offers/{offer['id']}", json={"use": []}, headers=owner)
    assert again.status_code == 409


def test_an_app_without_the_settings_endpoint_still_gets_the_hubs(
    client: TestClient, settings: Settings, fakes: Apps
) -> None:
    owner = {"X-CSRF-Token": client.get("/_hub/session").json()["csrf_token"]}
    client.put("/_hub/account/settings/profile", json=PROFILE, headers=owner)
    _setup(settings)

    def older(method: str, url: str, headers: dict[str, str], body: bytes | None) -> tuple[int, bytes]:
        if method == "GET" and url.endswith("/settings"):
            return 404, b"{}"
        return fakes(method, url, headers, body)

    jobs.JobRunner(settings, older).tick()
    assert any(c[:2] == ("PUT", "/_studio/accounts/acme-bakery/settings") for c in fakes.ledger.take())
    assert client.get("/_hub/account/settings/offers", headers=owner).json()["data"] == []


def test_updating_an_app_to_contract_2_joins_it(client: TestClient, settings: Settings, fakes: Apps) -> None:
    conn = connect(settings.database_path)
    with transaction(conn):
        account = conn.execute("SELECT id FROM accounts").fetchone()["id"]
        old = {k: v for k, v in LEDGER.items() if k != "uses_settings"} | {"contract": 1}
        app_id = apps.register(conn, apps.Manifest.model_validate(old), "http://127.0.0.1:9002")
        apps.enable(conn, account, app_id)
    run(settings, fakes)
    assert not _settings_calls(fakes.ledger)
    with transaction(conn):
        apps.register(conn, apps.Manifest.model_validate(LEDGER), "http://127.0.0.1:9002")
    run(settings, fakes)
    assert [c[0] for c in _settings_calls(fakes.ledger)] == ["GET", "PUT"]


# --------------------------------------------------------------------------- logos


PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 64


def test_logo_upload_is_served_publicly(client: TestClient, owner: dict[str, str]) -> None:
    r = client.post(
        "/_hub/account/settings/branding/logo_light",
        content=PNG,
        headers={**owner, "Content-Type": "image/png"},
    )
    assert r.status_code == 200, r.text
    address = r.json()["sections"]["branding"]["value"]["logo_light"]
    assert address.startswith("http://localhost:8090/_hub/brand/acme-bakery/logo_light-")
    client.cookies.clear()
    served = client.get(address.removeprefix("http://localhost:8090"))
    assert served.status_code == 200 and served.content == PNG
    assert "sandbox" in served.headers["content-security-policy"]

    owner = sign_in(client, OWNER["email"], OWNER["password"])
    bad = b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>'
    refused = client.post(
        "/_hub/account/settings/branding/icon",
        content=bad,
        headers={**owner, "Content-Type": "image/svg+xml"},
    )
    assert refused.status_code == 422
    wrong = client.post(
        "/_hub/account/settings/branding/icon",
        content=b"GIF89a",
        headers={**owner, "Content-Type": "image/gif"},
    )
    assert wrong.status_code == 415
    assert client.get("/_hub/brand/acme-bakery/../hub.db").status_code == 404

    gone = client.delete("/_hub/account/settings/branding/logo_light", headers=owner).json()
    assert gone["sections"]["branding"]["value"]["logo_light"] == ""
    assert client.get(address.removeprefix("http://localhost:8090")).status_code == 404


# --------------------------------------------------------------------------- sending


class Captured:
    def __init__(self, fail: MailError | None = None) -> None:
        self.sent: list[Message] = []
        self.fail = fail

    def factory(self, sending: Any, settings: Settings) -> Captured:
        return self

    def send(self, message: Message) -> None:
        if self.fail:
            raise self.fail
        self.sent.append(message)


def _mail(client: TestClient, cred: str, **extra: Any) -> Any:
    body = {
        "to": "sam@example.com",
        "subject": "Invoice INV-0001",
        "text": "Your invoice is attached.",
        **extra,
    }
    return client.post(
        "/_hub/api/apps/ledger/accounts/acme-bakery/mail",
        json=body,
        headers={"Authorization": f"Bearer {cred}"},
    )


def test_app_email_goes_through_campaigns_notifications(
    client: TestClient, settings: Settings, fakes: Apps
) -> None:
    creds = _setup(settings)
    run(settings, fakes)
    fakes.mail.take()
    queued = _mail(client, creds["ledger"], template="invoice", data={"number": "INV-0001"})
    assert queued.status_code == 202, queued.text
    run(settings, fakes)
    [(method, path, body)] = [c for c in fakes.mail.take() if "/actions/" in c[1]]
    assert (method, path) == ("POST", "/_studio/accounts/acme-bakery/actions/notifications.send")
    assert body["message"]["template"] == "invoice" and body["from_app"]["slug"] == "ledger"
    owner = {"X-CSRF-Token": client.get("/_hub/session").json()["csrf_token"]}
    [logged] = client.get("/_hub/account/sending/log", headers=owner).json()["data"]
    assert (logged["status"], logged["via"], logged["app"]) == ("sent", "notifications", "Ledger")


def test_without_campaign_it_goes_plain_with_the_accounts_sending(
    client: TestClient, settings: Settings, fakes: Apps, mailer: CaptureMailer
) -> None:
    creds = _setup(settings)
    conn = connect(settings.database_path)
    with transaction(conn):
        conn.execute("DELETE FROM account_apps WHERE app_id = (SELECT id FROM apps WHERE slug = 'mail')")
    owner = {"X-CSRF-Token": client.get("/_hub/session").json()["csrf_token"]}

    # Nothing set up: the server's mail, with replies pointed at the business.
    client.put("/_hub/account/settings/profile", json=PROFILE, headers=owner)
    _mail(client, creds["ledger"])
    run(settings, fakes, mailer=mailer)
    assert mailer.sent[-1].to == "sam@example.com" and "Reply to hello@acme.example" in mailer.sent[-1].text

    client.put("/_hub/account/settings/sending", json=SMTP, headers=owner)
    smtp = Captured()
    _mail(client, creds["ledger"])
    run(settings, fakes, sender_factory=smtp.factory)
    [sent] = smtp.sent
    assert (sent.from_name, sent.from_email, sent.reply_to) == (
        "Acme Bakery",
        "hello@acme.example",
        "hello@acme.example",
    )
    vias = [e["via"] for e in client.get("/_hub/account/sending/log", headers=owner).json()["data"]]
    assert vias == ["account", "server"]


def test_a_designed_email_goes_as_it_is_with_its_pictures(
    client: TestClient, settings: Settings, fakes: Apps
) -> None:
    """An app's own email design (Inbox's Email designs) isn't wrapped in the hub's layout or
    Campaign's, and the logo it carries stays in the email."""
    import base64

    creds = _setup(settings)
    owner = {"X-CSRF-Token": client.get("/_hub/session").json()["csrf_token"]}
    client.put("/_hub/account/settings/sending", json=SMTP, headers=owner)
    smtp = Captured()
    page = '<!doctype html><html><body><img src="cid:logo.1@inbox"><p>Hi</p></body></html>'
    picture = {
        "cid": "logo.1@inbox",
        "content_type": "image/png",
        "content": base64.b64encode(b"PNG").decode(),
    }
    queued = _mail(client, creds["ledger"], html=page, inline=[picture], designed=True)
    assert queued.status_code == 202, queued.text
    run(settings, fakes, sender_factory=smtp.factory)
    [sent] = smtp.sent
    assert sent.html == page and sent.designed and sent.inline[0].content == b"PNG"
    assert not [c for c in fakes.mail.take() if "/actions/" in c[1]]  # not through Campaign
    bad = dict(picture, content_type="text/html")
    assert _mail(client, creds["ledger"], html=page, inline=[bad], designed=True).status_code == 422


def test_failed_email_shows_in_needs_attention_and_can_be_retried(
    client: TestClient, settings: Settings, fakes: Apps
) -> None:
    creds = _setup(settings, ledger_on=True)
    conn = connect(settings.database_path)
    with transaction(conn):
        conn.execute("DELETE FROM account_apps WHERE app_id = (SELECT id FROM apps WHERE slug = 'mail')")
    owner = {"X-CSRF-Token": client.get("/_hub/session").json()["csrf_token"]}
    client.put("/_hub/account/settings/sending", json=SMTP, headers=owner)

    flaky = Captured(MailError("Couldn't send through smtp.example.com: timed out"))
    _mail(client, creds["ledger"])
    run(settings, fakes, sender_factory=flaky.factory)
    [waiting] = client.get("/_hub/account/sending/log", headers=owner).json()["data"]
    assert waiting["status"] == "waiting" and "timed out" in waiting["error"]

    flaky.fail = MailError("The mail server didn't accept the username or password", retry=False)
    run(settings, fakes, datetime.now(UTC) + timedelta(minutes=5), sender_factory=flaky.factory)
    [failed] = client.get("/_hub/account/sending/log", headers=owner).json()["data"]
    assert failed["status"] == "failed"
    items = client.get("/_hub/me/attention", headers=owner).json()["items"]
    assert any(i["key"] == "mail-failed" and i["title"] == "1 email wasn't sent" for i in items)

    assert client.post(f"/_hub/account/sending/log/{failed['id']}/retry", headers=owner).status_code == 200
    flaky.fail = None
    run(settings, fakes, sender_factory=flaky.factory)
    assert [m.to for m in flaky.sent] == ["sam@example.com"]
    items = client.get("/_hub/me/attention", headers=owner).json()["items"]
    assert not any(i["key"] == "mail-failed" for i in items)


def test_bad_messages_are_refused_up_front(client: TestClient, settings: Settings, fakes: Apps) -> None:
    creds = _setup(settings)
    assert _mail(client, creds["ledger"], to="not an address").status_code == 422
    assert _mail(client, creds["ledger"], headers={"X-Bad": "a\nBcc: x@y.z"}).status_code == 422
    assert _mail(client, "shc_wrong").status_code == 401


def test_send_a_test(client: TestClient, owner: dict[str, str]) -> None:
    refused = client.post("/_hub/account/sending/test", json={}, headers=owner)
    assert refused.status_code == 409
    client.put("/_hub/account/settings/sending", json=SMTP, headers=owner)
    captured = Captured()
    client.app.state.mail_sender_factory = captured.factory  # type: ignore[attr-defined]
    sent = client.post("/_hub/account/sending/test", json={}, headers=owner).json()
    assert sent == {"sent": True, "to": OWNER["email"]}
    assert captured.sent[0].from_email == "hello@acme.example"
    captured.fail = MailError("The mail server didn't accept the username or password", retry=False)
    failed = client.post("/_hub/account/sending/test", json={"to": "x@example.com"}, headers=owner).json()
    assert failed == {"sent": False, "error": "The mail server didn't accept the username or password"}


def test_an_app_can_keep_its_own_sending(client: TestClient, settings: Settings, fakes: Apps) -> None:
    _setup(settings)
    owner = {"X-CSRF-Token": client.get("/_hub/session").json()["csrf_token"]}
    client.put("/_hub/account/settings/sending", json=SMTP, headers=owner)
    run(settings, fakes)
    fakes.ledger.take()
    view = client.put("/_hub/account/sending/apps/ledger", json={"through_hub": False}, headers=owner).json()
    assert {a["slug"]: a["through_hub"] for a in view["apps_sending"]} == {"mail": True, "ledger": False}
    run(settings, fakes)
    [(_, _, doc)] = _settings_calls(fakes.ledger)
    assert doc["mail_through_hub"] is False


def test_setup_checklist_starts_with_the_business(client: TestClient, owner: dict[str, str]) -> None:
    steps = client.get("/_hub/me/attention", headers=owner).json()["checklist"]
    assert [s["key"] for s in steps][:2] == ["business", "email"]
    client.put("/_hub/account/settings/profile", json=PROFILE, headers=owner)
    steps = client.get("/_hub/me/attention", headers=owner).json()["checklist"]
    assert next(s for s in steps if s["key"] == "business")["done"] is True


def test_exports_carry_the_business_settings(
    client: TestClient, owner: dict[str, str], settings: Settings
) -> None:
    from studiohub import backups, business

    client.put("/_hub/account/settings/profile", json=PROFILE, headers=owner)
    client.put("/_hub/account/settings/sending", json=SMTP, headers=owner)
    conn = connect(settings.database_path)
    account = conn.execute("SELECT * FROM accounts").fetchone()
    archive = backups.export(settings, conn, account)
    name = backups.import_account(settings, conn, archive, username="acme-copy")
    copy = conn.execute("SELECT id FROM accounts WHERE username = ?", (name,)).fetchone()["id"]
    assert business.section(conn, copy, "profile").trading_name == "Acme Bakery"
    assert business.section(conn, copy, "sending").smtp.password == "s3cret"


def test_attachments_go_with_the_email(client: TestClient, settings: Settings, fakes: Apps) -> None:
    import base64

    creds = _setup(settings)
    run(settings, fakes)
    fakes.mail.take()
    pdf = base64.b64encode(b"%PDF-1.4 INV-0001").decode()
    queued = _mail(
        client,
        creds["ledger"],
        attachments=[{"filename": "INV-0001.pdf", "content_type": "application/pdf", "content": pdf}],
    )
    assert queued.status_code == 202, queued.text
    run(settings, fakes)
    [(_, _, body)] = [c for c in fakes.mail.take() if "/actions/" in c[1]]
    assert body["message"]["attachments"] == [
        {"filename": "INV-0001.pdf", "content_type": "application/pdf", "content": pdf}
    ]
    bad = _mail(client, creds["ledger"], attachments=[{"filename": "x.pdf", "content": "not base64!"}])
    assert bad.status_code == 422
