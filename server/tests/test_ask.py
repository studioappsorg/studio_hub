"""0.12: one app asking another straight away, through the hub (`ask` and `answers`)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from studiohub import apps, jobs, jws
from studiohub.config import Settings
from studiohub.db import connect, transaction
from studiohub.keys import signing_keys

ROLES = [{"id": "owner", "name": "Owner"}, {"id": "user", "name": "User"}]
BASE = {"contract": 2, "roles": ROLES, "default_role": "user"}
HOLD = {"name": "credits.hold", "callers": ["bookings"], "summary": "Hold a class from someone's pack"}
MEMBERS = {**BASE, "slug": "members", "name": "Members", "version": "0.8.0", "answers": [HOLD]}
BOOKINGS = {**BASE, "slug": "bookings", "name": "Bookings", "version": "0.23.0"}
LEDGER = {**BASE, "slug": "ledger", "name": "Ledger", "version": "0.20.0"}


def setup(settings: Settings, members_on: bool = True) -> dict[str, str]:
    conn = connect(settings.database_path)
    creds: dict[str, str] = {}
    with transaction(conn):
        account = conn.execute("SELECT id FROM accounts").fetchone()["id"]
        for n, manifest in enumerate((MEMBERS, BOOKINGS, LEDGER)):
            app_id = apps.register(conn, apps.Manifest.model_validate(manifest), f"http://127.0.0.1:910{n}")
            creds[str(manifest["slug"])] = apps.new_credential(conn, app_id)
            if manifest is not MEMBERS or members_on:
                apps.enable(conn, account, app_id)
    conn.close()
    return creds


def ask(client: TestClient, cred: str, app: str, question: dict[str, Any], name: str = "credits.hold") -> Any:
    return client.post(f"/_hub/api/apps/{app}/accounts/acme-bakery/ask/members/{name}", json=question,
                       headers={"Authorization": f"Bearer {cred}"})  # fmt: skip


def test_an_app_asks_another_and_gets_its_answer(
    client: TestClient, settings: Settings, owner: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    creds = setup(settings)
    seen: list[tuple[str, dict[str, str], Any]] = []

    def members(
        method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float = 10
    ) -> Any:
        seen.append((url, headers, json.loads(body or b"{}")))
        if json.loads(body or b"{}").get("email") == "nobody@example.com":
            return 409, b'{"code": "no-credit", "packs": []}'
        return 200, b'{"held": 1}'

    monkeypatch.setattr(jobs, "http", members)
    r = ask(client, creds["bookings"], "bookings", {"email": "sarah@example.com", "ref": "bk_1"})
    assert r.status_code == 200 and r.json() == {"held": 1}
    url, headers, question = seen[0]
    assert url == "http://127.0.0.1:9100/_studio/accounts/acme-bakery/answers/credits.hold"
    assert question == {"email": "sarah@example.com", "ref": "bk_1"}
    keys = {k.kid: k.public for k in signing_keys(settings)}
    claims = jws.verify(headers["Authorization"].removeprefix("Bearer "), keys, audience="members")
    assert claims["aud"] == "members" and claims["from"] == "bookings" and claims["sub"] == "studiohub"
    # Its "no" comes back as it is.
    no = ask(client, creds["bookings"], "bookings", {"email": "nobody@example.com"})
    assert no.status_code == 409 and no.json()["code"] == "no-credit"


def test_only_declared_callers_and_apps_the_account_uses(
    client: TestClient, settings: Settings, owner: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    creds = setup(settings)
    monkeypatch.setattr(jobs, "http", lambda *a, **k: (200, b"{}"))
    assert ask(client, creds["ledger"], "ledger", {}).status_code == 403  # not a caller
    assert ask(client, creds["bookings"], "bookings", {}, name="credits.drain").status_code == 403
    assert ask(client, "shc_wrong", "bookings", {}).status_code == 401
    assert ask(client, creds["ledger"], "bookings", {}).status_code == 401  # someone else's credential


def test_an_account_without_the_other_app(
    client: TestClient, settings: Settings, owner: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    creds = setup(settings, members_on=False)
    monkeypatch.setattr(jobs, "http", lambda *a, **k: (200, b"{}"))
    assert ask(client, creds["bookings"], "bookings", {}).status_code == 404


def test_an_app_that_fails_or_cant_be_reached(
    client: TestClient, settings: Settings, owner: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    creds = setup(settings)
    monkeypatch.setattr(jobs, "http", lambda *a, **k: (500, b"oops"))
    assert ask(client, creds["bookings"], "bookings", {}).json()["status"] == 502

    def down(*a: Any, **k: Any) -> Any:
        raise OSError("connection refused")

    monkeypatch.setattr(jobs, "http", down)
    r = ask(client, creds["bookings"], "bookings", {})
    assert r.status_code == 502 and "didn't answer" in r.json()["title"]
