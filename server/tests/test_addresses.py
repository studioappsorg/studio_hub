"""0.13: app addresses, a business's own name for some of an app's public pages."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from studiohub import apps, jobs
from studiohub.config import Settings
from studiohub.db import connect, transaction
from studiohub.edge import EdgeRefused
from studiohub.gateway import caddyfile
from studiohub.runner import routes_config

ROLES = [{"id": "owner", "name": "Owner"}, {"id": "user", "name": "User"}]
AREA = {"name": "members", "summary": "The member area", "root": "/my/", "paths": ["/assets/"]}
MEMBERS = {"contract": 2, "roles": ROLES, "default_role": "user", "slug": "members", "name": "Members",
           "public_paths": ["/my/", "/assets/"], "addresses": [AREA]}  # fmt: skip
BOOKINGS = {**MEMBERS, "slug": "bookings", "name": "Bookings", "addresses": []}
HOST = "members.swanriveryoga.com"


class Fake:
    """DNS, Caddy and https as the test says."""

    def __init__(self) -> None:
        self.dns: dict[str, set[str]] = {}
        self.sites: list[str] = []
        self.https: set[str] = set()
        self.refuse = False

    def resolve(self, name: str) -> set[str]:
        return self.dns.get(name, set())

    def write(self, text: str) -> None:
        if self.refuse and HOST in text:
            raise EdgeRefused("no")
        self.sites.append(text)

    def get(self, url: str) -> tuple[int, bytes]:
        return (404, b"") if any(url.startswith(f"https://{h}/") for h in self.https) else (0, b"")


@pytest.fixture
def fake(client: TestClient) -> Fake:
    f = Fake()
    state = client.app.state  # type: ignore[attr-defined]
    state.resolver, state.site_writer, state.http_get = f.resolve, f.write, f.get
    return f


def setup(settings: Settings) -> dict[str, str]:
    conn = connect(settings.database_path)
    creds = {}
    with transaction(conn):
        account = conn.execute("SELECT id FROM accounts").fetchone()["id"]
        for n, manifest in enumerate((MEMBERS, BOOKINGS)):
            app_id = apps.register(conn, apps.Manifest.model_validate(manifest), f"http://127.0.0.1:910{n}")
            conn.execute("UPDATE apps SET status = 'installed' WHERE id = ?", (app_id,))
            creds[str(manifest["slug"])] = apps.new_credential(conn, app_id)
            apps.enable(conn, account, app_id)
    conn.close()
    return creds


def url(app: str = "members", name: str = "members") -> str:
    return f"/_hub/api/apps/{app}/accounts/acme-bakery/addresses/{name}"


def auth(cred: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {cred}"}


def pending(settings: Settings, kind: str) -> int:
    conn = connect(settings.database_path)
    try:
        return int(
            conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE type = ? AND status = 'pending'", (kind,)
            ).fetchone()[0]
        )
    finally:
        conn.close()


def test_only_public_pages_can_be_declared() -> None:
    with pytest.raises(ValidationError, match="public paths"):
        apps.Manifest.model_validate({**MEMBERS, "addresses": [{**AREA, "root": "/admin/"}]})
    with pytest.raises(ValidationError, match="public paths"):
        apps.Manifest.model_validate({**MEMBERS, "addresses": [{**AREA, "paths": ["/api/"]}]})


def test_waits_for_dns_then_serves_and_goes_live(
    client: TestClient, settings: Settings, owner: dict[str, str], fake: Fake
) -> None:
    creds = setup(settings)
    r = client.put(url(), json={"host": "https://Members.SwanRiverYoga.com/"}, headers=auth(creds["members"]))
    assert r.status_code == 200, r.text
    assert r.json()["host"] == HOST and r.json()["status"] == "waiting"
    assert r.json()["record"]["name"] == HOST and not fake.sites
    assert pending(settings, "addresses") == 1  # Members is told

    # The DNS record arrives: Caddy serves it, and is getting the certificate.
    fake.dns[HOST] = {"203.0.113.10"}
    r = client.post(url() + "/check", headers=auth(creds["members"]))
    assert r.json()["status"] == "certificate"
    site = fake.sites[-1]
    assert f"\n{HOST} {{" in site
    assert "request_header X-Studio-Account acme-bakery" in site and f"X-Studio-Address {HOST}" in site
    assert "rewrite * /members/my{uri}" in site and "@path0 path /assets/*" in site
    assert "handle @studio {\n\t\trespond 404" in site

    # It answers over https: live.
    fake.https.add(HOST)
    r = client.post(url() + "/check", headers=auth(creds["members"]))
    assert r.json()["status"] == "live" and r.json()["live_at"]
    listed = client.get(
        "/_hub/api/apps/members/accounts/acme-bakery/addresses", headers=auth(creds["members"])
    )
    assert [a["host"] for a in listed.json()["addresses"]] == [HOST]

    # Taken away: the block goes.
    assert client.delete(url(), headers=auth(creds["members"])).status_code == 204
    assert HOST not in fake.sites[-1]


def test_names_that_cant_be_used(
    client: TestClient, settings: Settings, owner: dict[str, str], fake: Fake
) -> None:
    creds = setup(settings)
    assert client.put(url(), json={"host": "not a name"}, headers=auth(creds["members"])).status_code == 422
    assert (
        client.put(url(name="shop"), json={"host": HOST}, headers=auth(creds["members"])).status_code == 404
    )
    assert (
        client.put(url("bookings"), json={"host": HOST}, headers=auth(creds["bookings"])).status_code == 404
    )
    assert client.put(url(), json={"host": HOST}, headers=auth(creds["bookings"])).status_code == 401
    assert client.put(url(), json={"host": HOST}, headers=auth(creds["members"])).status_code == 200
    # Another account can't have it.
    conn = connect(settings.database_path)
    with transaction(conn):
        conn.execute("UPDATE app_addresses SET name = 'other'")
    conn.close()
    taken = client.put(url(), json={"host": HOST}, headers=auth(creds["members"]))
    assert taken.status_code == 409 and "already" in taken.json()["detail"]


def test_the_hubs_own_name_and_mail_names(
    client: TestClient, settings: Settings, owner: dict[str, str], fake: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    creds = setup(settings)
    named = dataclasses.replace(
        settings, caddy_site="studio.swanriveryoga.com", base_url="https://studio.swanriveryoga.com"
    )
    monkeypatch.setattr(client.app.state, "settings", named)  # type: ignore[attr-defined]
    for host in ("studio.swanriveryoga.com", "mail.swanriveryoga.com"):
        r = client.put(url(), json={"host": host}, headers=auth(creds["members"]))
        assert r.status_code == 409, host


def test_a_refused_name_is_a_problem_and_the_rest_still_served(
    client: TestClient, settings: Settings, owner: dict[str, str], fake: Fake
) -> None:
    creds = setup(settings)
    fake.dns[HOST] = {"203.0.113.10"}
    fake.refuse = True
    r = client.put(url(), json={"host": HOST}, headers=auth(creds["members"]))
    assert r.json()["status"] == "problem" and "refused" in r.json()["detail"]
    assert fake.sites and HOST not in fake.sites[-1]


def test_housekeeping_checks_again_and_the_app_is_told(
    client: TestClient, settings: Settings, owner: dict[str, str], fake: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    creds = setup(settings)
    client.put(url(), json={"host": HOST}, headers=auth(creds["members"]))
    fake.dns[HOST] = {"203.0.113.10"}
    edged = dataclasses.replace(settings, edge_sites_dir="/tmp/sites")
    dispatcher = jobs.JobRunner(edged, resolver=fake.resolve, http_get=fake.get)
    conn = connect(settings.database_path)
    dispatcher.check_addresses(conn)
    row = conn.execute("SELECT status FROM app_addresses").fetchone()
    reload = conn.execute("SELECT COUNT(*) FROM installs WHERE type = 'reload_routes'").fetchone()[0]
    conn.close()
    assert row["status"] == "certificate" and reload == 1

    sent: list[tuple[str, str, Any]] = []
    monkeypatch.setattr(
        dispatcher, "_call", lambda app, method, path, body=None, **k: sent.append((method, path, body))
    )
    dispatcher.tick()
    put = [s for s in sent if s[1].endswith("/addresses")]
    assert put and put[-1][0] == "PUT" and put[-1][2]["addresses"][0]["status"] == "certificate"


def test_the_caddyfile_block() -> None:
    from studiohub.addresses import Route

    route = Route(HOST, "http://studio-members:8080", "members", "/my/", (), "swan", "acc_1")
    text = caddyfile([], site=":8000", hub="hub:8000", snippet="studiohub", addresses=[route])
    block = text.split(f"\n{HOST} {{\n", 1)[1]
    assert block.startswith("\timport studio studiohub\n\trequest_header -X-Studio-*\n")
    assert "reverse_proxy studio-members:8080" in block and "@path0" not in block


def test_routes_config_leaves_out_waiting_names(
    client: TestClient, settings: Settings, owner: dict[str, str], fake: Fake
) -> None:
    creds = setup(settings)
    client.put(url(), json={"host": HOST}, headers=auth(creds["members"]))
    conn = connect(settings.database_path)
    try:
        assert HOST not in routes_config(settings, conn)
    finally:
        conn.close()
