"""Demo accounts (docs/Demo-Design.md): the Demo module loads a sample business through the hub."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from studiohub import apps, business, jobs
from studiohub.config import Settings
from studiohub.db import connect, transaction

from .conftest import sign_in

DEMO = {
    "slug": "demo",
    "name": "Demo",
    "version": "0.1.0",
    "contract": 2,
    "roles": [{"id": "owner", "name": "Owner"}],
    "default_role": "owner",
    "demo_module": True,
}
CONTACT = {
    "slug": "contact",
    "name": "Contact",
    "contract": 2,
    "roles": [{"id": "owner", "name": "Owner"}, {"id": "user", "name": "User"}],
    "default_role": "user",
    "demo": {"format": 1},
}
LEDGER = {
    "slug": "ledger",
    "name": "Ledger",
    "contract": 2,
    "roles": [{"id": "owner", "name": "Owner"}, {"id": "accountant", "name": "Accountant"}],
    "default_role": "accountant",
    "demo": {"format": 1},
}
FORMS = {  # no loader yet
    "slug": "forms",
    "name": "Forms",
    "roles": [{"id": "owner", "name": "Owner"}, {"id": "user", "name": "User"}],
    "default_role": "user",
}
UPSTREAMS = {"demo": "http://127.0.0.1:9100", "contact": "http://127.0.0.1:9101",
             "ledger": "http://127.0.0.1:9102", "forms": "http://127.0.0.1:9103"}  # fmt: skip

SINK = {
    "method": "smtp",
    "from_name": "Swan River Yoga",
    "from_email": "hello@swanriveryoga.example",
    "smtp": {"host": "sink.getstudioapps.com", "port": 587, "username": "demo", "password": "s3cret"},
}


def run_body(**changes: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "kind": "load",
        "sink_host": "sink.getstudioapps.com",
        "notice": "Demo · resets daily at 2:00",
        "people": [
            {"key": "priya", "name": "Priya Nair", "email": "user@swanriveryoga.example",
             "password": "demo-yoga-1234", "apps": {"contact": "user", "ledger": "accountant", "nope": "x"}},
            {"key": "jordan", "name": "Jordan Ellis", "email": "accounts@swanriveryoga.example",
             "password": "demo-yoga-1234", "apps": {"*": "default", "ledger": "accountant"}},
        ],
        "settings": {"regional": {"time_zone": "Australia/Perth", "currency": "AUD"}},
        "apps": {
            "contact": {"format": 1, "records": {"people": [{"key": "sarah", "name": "Sarah Whitfield"}]}},
            "ledger": {"format": 1, "records": {"invoices": [{"key": "inv-1", "contact": "contact.sarah"}]}},
            "forms": {"format": 1, "records": {}},
        },
    }  # fmt: skip
    body.update(changes)
    return body


class Fakes:
    """The apps' /_studio endpoints, recording what the hub sent."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []
        self.empty = {"contact": True, "ledger": True}
        self.fail: set[str] = set()

    def __call__(
        self, method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        slug = next(s for s, u in UPSTREAMS.items() if url.startswith(u))
        sent = json.loads(body) if body else None
        self.calls.append((method, url.split(UPSTREAMS[slug], 1)[1], sent))
        if "/demo" in url and slug in ("forms", "demo"):
            return 404, b'{"title":"Not found"}'
        if method == "GET" and url.endswith("/demo"):
            return 200, json.dumps({"empty": self.empty[slug], "format": 1}).encode()
        if url.endswith("/demo/load"):
            if slug in self.fail:
                return 500, b'{"title":"Ledger fell over"}'
            ids = {r["key"]: f"{slug}_{r['key']}" for rs in sent["records"].values() for r in rs}
            return 200, json.dumps({"ids": ids, "counts": {"records": len(ids)}, "warnings": []}).encode()
        return 204, b""


@pytest.fixture
def creds(client: TestClient, owner: dict[str, str], settings: Settings) -> dict[str, str]:
    conn = connect(settings.database_path)
    out = {}
    with transaction(conn):
        account = conn.execute("SELECT id FROM accounts").fetchone()["id"]
        for manifest in (DEMO, CONTACT, LEDGER, FORMS):
            app_id = apps.register(conn, apps.Manifest.model_validate(manifest), UPSTREAMS[manifest["slug"]])
            out[manifest["slug"]] = apps.new_credential(conn, app_id)
            apps.enable(conn, account, app_id)
    conn.close()
    r = client.put("/_hub/account/settings/sending", json=SINK, headers=owner)
    assert r.status_code == 200, r.text
    return out


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class Runner:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.fakes = Fakes()

    def __call__(
        self, method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        if body and url.endswith("/demo/load"):
            slug = next(s for s, u in UPSTREAMS.items() if url.startswith(u))
            body = json.dumps({**json.loads(body), "_to": slug}).encode()
        return self.fakes(method, url, headers, body)

    def tick(self) -> None:
        jobs.JobRunner(self.settings, self).run_demo(connect(self.settings.database_path), _now())


def _now() -> Any:
    from datetime import UTC, datetime

    return datetime.now(UTC)


@pytest.fixture
def runner(settings: Settings) -> Runner:
    return Runner(settings)


def start(client: TestClient, token: str, body: dict[str, Any] | None = None) -> str:
    r = client.post(
        "/_hub/api/apps/demo/accounts/acme-bakery/demo/runs", json=body or run_body(), headers=bearer(token)
    )
    assert r.status_code == 202, r.text
    return str(r.json()["id"])


def outcome(client: TestClient, token: str, run_id: str) -> dict[str, Any]:
    r = client.get(f"/_hub/api/apps/demo/accounts/acme-bakery/demo/runs/{run_id}", headers=bearer(token))
    assert r.status_code == 200, r.text
    return dict(r.json())


# --------------------------------------------------------------------------- tests


def test_only_the_demo_module_may_load_a_sample_business(client: TestClient, creds: dict[str, str]) -> None:
    r = client.post(
        "/_hub/api/apps/contact/accounts/acme-bakery/demo/runs",
        json=run_body(),
        headers=bearer(creds["contact"]),
    )
    assert r.status_code == 403
    r = client.get("/_hub/api/apps/contact/accounts/acme-bakery/demo", headers=bearer(creds["contact"]))
    assert r.status_code == 403


def test_status_says_where_mail_goes_and_which_apps_load(client: TestClient, creds: dict[str, str]) -> None:
    r = client.get("/_hub/api/apps/demo/accounts/acme-bakery/demo", headers=bearer(creds["demo"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["demo"] is False
    assert body["sending"] == {"method": "smtp", "host": "sink.getstudioapps.com"}
    formats = {a["slug"]: a["format"] for a in body["apps"]}
    assert formats == {"contact": 1, "ledger": 1, "forms": None}  # the Demo module itself isn't listed


def test_loads_people_settings_and_every_app_in_order(
    client: TestClient, creds: dict[str, str], runner: Runner, settings: Settings
) -> None:
    run_id = start(client, creds["demo"])
    runner.tick()
    result = outcome(client, creds["demo"], run_id)
    assert result["status"] == "done", result
    apps_result = result["result"]["apps"]
    assert apps_result["contact"]["status"] == "loaded"
    assert apps_result["ledger"]["status"] == "loaded"
    assert apps_result["forms"]["status"] == "skipped"  # no loader yet
    assert result["result"]["backup"]

    loads = [(p, b) for m, p, b in runner.fakes.calls if p.endswith("/demo/load")]
    assert [b["_to"] for _, b in loads] == ["contact", "ledger"]  # people before what they bought
    contact, ledger = loads[0][1], loads[1][1]
    assert contact["replace"] is False and contact["refs"] == {}
    assert ledger["refs"] == {"contact.sarah": "contact_sarah"}  # IDs passed on
    assert set(ledger["people"]) == {"priya", "jordan"}
    assert ledger["business"]["time_zone"] == "Australia/Perth"

    conn = connect(settings.database_path)
    people = conn.execute("SELECT email, demo, status FROM users WHERE demo = 1 ORDER BY email").fetchall()
    assert [(p["email"], p["status"]) for p in people] == [
        ("accounts@swanriveryoga.example", "active"), ("user@swanriveryoga.example", "active"),
    ]  # fmt: skip
    grants = apps.grants_for_user(conn, ledger["people"]["priya"])
    assert grants == {"contact": "user", "ledger": "accountant"}
    # "*": every app but Demo, with its everyday role; a named one overrides it.
    assert apps.grants_for_user(conn, ledger["people"]["jordan"]) == {
        "contact": "user", "ledger": "accountant", "forms": "user",
    }  # fmt: skip
    stored_request = conn.execute("SELECT request FROM demo_runs").fetchone()[0]
    assert "demo-yoga-1234" not in stored_request  # passwords aren't kept once run

    # The bar's notice, and the demo login works but keeps its password.
    session = client.get("/_hub/session").json()
    assert session["account"]["demo_notice"] == "Demo · resets daily at 2:00"
    headers = sign_in(client, "user@swanriveryoga.example", "demo-yoga-1234")
    r = client.post(
        "/_hub/me/password",
        json={"current_password": "demo-yoga-1234", "new_password": "something else entirely"},
        headers=headers,
    )
    assert r.status_code == 403
    assert "same one" in r.text


def test_refuses_unless_mail_goes_to_the_sink(
    client: TestClient, creds: dict[str, str], owner: dict[str, str], runner: Runner
) -> None:
    real = {**SINK, "smtp": {**SINK["smtp"], "host": "smtp.postmarkapp.com"}}
    client.put("/_hub/account/settings/sending", json=real, headers=owner)
    run_id = start(client, creds["demo"])
    runner.tick()
    result = outcome(client, creds["demo"], run_id)
    assert result["status"] == "failed"
    assert "smtp.postmarkapp.com" in result["error"] and "Settings > Email" in result["error"]
    assert not [c for c in runner.fakes.calls if c[1].endswith("/load")]  # nothing touched


def test_its_own_sink_takes_the_accounts_email(
    client: TestClient, creds: dict[str, str], owner: dict[str, str], runner: Runner, settings: Settings
) -> None:
    """Demo 0.2.0 brings its own sink: the run points every app's email at the module's container,
    whatever the account had (its apps are empty, so it's new), and needs nothing set up first."""
    real = {**SINK, "smtp": {**SINK["smtp"], "host": "smtp.postmarkapp.com"}}
    client.put("/_hub/account/settings/sending", json=real, headers=owner)
    own = {"port": 1025, "from_name": "Swan River Yoga", "from_email": "hello@swanriveryoga.example"}
    body = run_body(own_sink=own)
    del body["sink_host"]
    run_id = start(client, creds["demo"], body)
    runner.tick()
    result = outcome(client, creds["demo"], run_id)
    assert result["status"] == "done", result
    assert result["result"]["sink"] == "127.0.0.1:1025"  # the Demo module's own address
    status = client.get("/_hub/api/apps/demo/accounts/acme-bakery/demo", headers=bearer(creds["demo"])).json()
    assert status["sending"] == {"method": "smtp", "host": "127.0.0.1"}
    conn = connect(settings.database_path)
    account_id = conn.execute("SELECT id FROM accounts WHERE username = 'acme-bakery'").fetchone()[0]
    sending = business.section(conn, account_id, "sending")
    assert (sending.smtp.port, sending.smtp.security, sending.smtp.username) == (1025, "none", "")
    assert sending.from_email == "hello@swanriveryoga.example"


def test_a_run_names_one_sink(client: TestClient, creds: dict[str, str]) -> None:
    url = "/_hub/api/apps/demo/accounts/acme-bakery/demo/runs"
    neither = run_body()
    del neither["sink_host"]
    both = run_body(own_sink={"port": 1025, "from_email": "hello@swanriveryoga.example"})
    for body in (neither, both):
        assert client.post(url, json=body, headers=bearer(creds["demo"])).status_code == 422


def test_refuses_an_account_with_real_data(client: TestClient, creds: dict[str, str], runner: Runner) -> None:
    runner.fakes.empty["ledger"] = False
    run_id = start(client, creds["demo"])
    runner.tick()
    result = outcome(client, creds["demo"], run_id)
    assert result["status"] == "failed"
    assert result["error"].startswith("Ledger already has data")
    assert not [c for c in runner.fakes.calls if c[1].endswith("/load")]


def test_reset_replaces_without_checking_and_keeps_people_in_step(
    client: TestClient, creds: dict[str, str], runner: Runner, settings: Settings
) -> None:
    first = start(client, creds["demo"])
    runner.tick()
    assert outcome(client, creds["demo"], first)["status"] == "done"
    runner.fakes.calls.clear()
    runner.fakes.empty["ledger"] = False  # it has the sample data now; a reset doesn't ask

    body = run_body(kind="reset")
    body["people"] = body["people"][:1]  # Jordan left the scenario
    second = start(client, creds["demo"], body)
    runner.tick()
    result = outcome(client, creds["demo"], second)
    assert result["status"] == "done", result
    assert not [c for c in runner.fakes.calls if c[0] == "GET"]
    assert all(b["replace"] is True for m, p, b in runner.fakes.calls if p.endswith("/load"))
    assert "backup" not in result["result"]

    conn = connect(settings.database_path)
    emails = [r[0] for r in conn.execute("SELECT email FROM users WHERE demo = 1")]
    assert emails == ["user@swanriveryoga.example"]
    assert (
        conn.execute("SELECT count(*) FROM users WHERE email = 'user@swanriveryoga.example'").fetchone()[0]
        == 1
    )


def test_one_app_failing_doesnt_stop_the_others(
    client: TestClient, creds: dict[str, str], runner: Runner
) -> None:
    runner.fakes.fail.add("contact")
    run_id = start(client, creds["demo"])
    runner.tick()
    result = outcome(client, creds["demo"], run_id)
    assert result["status"] == "partial"
    assert result["result"]["apps"]["contact"]["status"] == "failed"
    assert "500" in result["result"]["apps"]["contact"]["reason"]
    assert result["result"]["apps"]["ledger"]["status"] == "loaded"


def test_a_format_the_app_doesnt_load_is_skipped(
    client: TestClient, creds: dict[str, str], runner: Runner
) -> None:
    body = run_body()
    body["apps"]["ledger"]["format"] = 2
    run_id = start(client, creds["demo"], body)
    runner.tick()
    ledger = outcome(client, creds["demo"], run_id)["result"]["apps"]["ledger"]
    assert ledger["status"] == "skipped" and "format 2" in ledger["reason"]


def test_never_changes_sending_and_one_run_at_a_time(client: TestClient, creds: dict[str, str]) -> None:
    r = client.post(
        "/_hub/api/apps/demo/accounts/acme-bakery/demo/runs",
        json=run_body(settings={"sending": {"method": ""}}),
        headers=bearer(creds["demo"]),
    )
    assert r.status_code == 409 and "email" in r.json()["title"]
    start(client, creds["demo"])
    r = client.post(
        "/_hub/api/apps/demo/accounts/acme-bakery/demo/runs", json=run_body(), headers=bearer(creds["demo"])
    )
    assert r.status_code == 409


def test_a_real_person_with_a_demo_address_is_left_alone(
    client: TestClient, creds: dict[str, str], owner: dict[str, str], runner: Runner, settings: Settings
) -> None:
    r = client.post(
        "/_hub/users",
        json={"email": "user@swanriveryoga.example", "name": "Real Person", "role": "user"},
        headers=owner,
    )
    assert r.status_code == 201, r.text
    run_id = start(client, creds["demo"])
    runner.tick()
    result = outcome(client, creds["demo"], run_id)
    assert any("real person" in w for w in result["result"]["warnings"])
    conn = connect(settings.database_path)
    row = conn.execute("SELECT name, demo FROM users WHERE email = 'user@swanriveryoga.example'").fetchone()
    assert (row["name"], row["demo"]) == ("Real Person", 0)


def test_ending_demo_takes_the_notice_away(client: TestClient, creds: dict[str, str], runner: Runner) -> None:
    start(client, creds["demo"])
    runner.tick()
    assert client.get("/_hub/session").json()["account"]["demo_notice"]
    r = client.delete("/_hub/api/apps/demo/accounts/acme-bakery/demo", headers=bearer(creds["demo"]))
    assert r.status_code == 204
    assert client.get("/_hub/session").json()["account"]["demo_notice"] == ""
