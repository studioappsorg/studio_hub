"""Iteration F8: teams give a group of people the same apps in one go."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from studiohub.config import Settings
from studiohub.db import connect
from tests.conftest import CaptureMailer


def invite(client: TestClient, headers: dict[str, str], email: str, **extra: Any) -> dict[str, Any]:
    response = client.post("/_hub/users", json={"email": email, **extra}, headers=headers)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def team(client: TestClient, headers: dict[str, str], name: str) -> dict[str, Any]:
    response = client.post("/_hub/teams", json={"name": name}, headers=headers)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def grants(client: TestClient, user_id: str) -> dict[str, str]:
    body: dict[str, str] = client.get(f"/_hub/users/{user_id}").json()["grants"]
    return body


def pushes(settings: Settings, user_id: str) -> int:
    """Jobs telling apps about this person (how access changes reach the apps)."""
    conn = connect(settings.database_path)
    try:
        return int(
            conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE type = 'user' AND user_id = ?", (user_id,)
            ).fetchone()[0]
        )
    finally:
        conn.close()


def test_joining_a_team_gives_its_apps_and_tells_them(
    client: TestClient, with_apps: dict[str, str], settings: Settings
) -> None:
    bo = invite(client, with_apps, "bo@example.com")
    accounts = team(client, with_apps, "Accounts")
    assert (
        client.put(
            f"/_hub/teams/{accounts['id']}/apps/ledger", json={"role": "user"}, headers=with_apps
        ).status_code
        == 200
    )
    before = pushes(settings, bo["id"])
    changed = client.put(
        f"/_hub/teams/{accounts['id']}/people", json={"people": [bo["id"]]}, headers=with_apps
    )
    assert changed.status_code == 200, changed.text
    assert [p["email"] for p in changed.json()["people"]] == ["bo@example.com"]
    assert grants(client, bo["id"]) == {"ledger": "user"}
    assert pushes(settings, bo["id"]) > before  # Ledger is told straight away

    person = client.get(f"/_hub/users/{bo['id']}").json()
    assert person["teams"] == [{"id": accounts["id"], "name": "Accounts"}]
    assert person["grant_sources"]["ledger"] == [
        {"role": "user", "from": "team", "team": {"id": accounts["id"], "name": "Accounts"}}
    ]


def test_leaving_keeps_apps_given_directly_or_by_another_team(
    client: TestClient, with_apps: dict[str, str]
) -> None:
    bo = invite(client, with_apps, "bo@example.com", grants=[{"app": "mail", "role": "viewer"}])
    one, two = team(client, with_apps, "Front desk"), team(client, with_apps, "Marketing")
    for t in (one, two):
        client.put(f"/_hub/teams/{t['id']}/apps/mail", json={"role": "editor"}, headers=with_apps)
    client.put(f"/_hub/teams/{one['id']}/apps/ledger", json={"role": "user"}, headers=with_apps)
    for t in (one, two):
        client.put(f"/_hub/teams/{t['id']}/people", json={"people": [bo["id"]]}, headers=with_apps)
    assert grants(client, bo["id"]) == {"mail": "editor", "ledger": "user"}

    client.put(f"/_hub/teams/{one['id']}/people", json={"people": []}, headers=with_apps)
    assert grants(client, bo["id"]) == {"mail": "editor"}  # Marketing still gives Campaign; Ledger went
    client.delete(f"/_hub/teams/{two['id']}", headers=with_apps)
    assert grants(client, bo["id"]) == {"mail": "viewer"}  # back to what was given directly


def test_two_teams_with_different_roles_give_the_higher(
    client: TestClient, with_apps: dict[str, str]
) -> None:
    bo = invite(client, with_apps, "bo@example.com")
    low, high = team(client, with_apps, "Readers"), team(client, with_apps, "Writers")
    client.put(f"/_hub/teams/{low['id']}/apps/mail", json={"role": "viewer"}, headers=with_apps)
    client.put(f"/_hub/teams/{high['id']}/apps/mail", json={"role": "owner"}, headers=with_apps)
    for t in (low, high):
        client.put(f"/_hub/teams/{t['id']}/people", json={"people": [bo["id"]]}, headers=with_apps)
    assert grants(client, bo["id"]) == {"mail": "owner"}  # the manifest lists Owner first
    client.put(f"/_hub/teams/{high['id']}/apps/mail", json={"role": "editor"}, headers=with_apps)
    assert grants(client, bo["id"]) == {"mail": "editor"}
    client.delete(f"/_hub/teams/{high['id']}/apps/mail", headers=with_apps)
    assert grants(client, bo["id"]) == {"mail": "viewer"}


def test_a_direct_role_and_a_team_role_give_the_higher(client: TestClient, with_apps: dict[str, str]) -> None:
    bo = invite(client, with_apps, "bo@example.com")
    t = team(client, with_apps, "Writers")
    client.put(f"/_hub/teams/{t['id']}/apps/mail", json={"role": "editor"}, headers=with_apps)
    client.put(f"/_hub/teams/{t['id']}/people", json={"people": [bo["id"]]}, headers=with_apps)
    client.put(f"/_hub/users/{bo['id']}/apps/mail", json={"role": "viewer"}, headers=with_apps)
    assert grants(client, bo["id"]) == {"mail": "editor"}  # a lower direct role doesn't lower it
    client.put(f"/_hub/users/{bo['id']}/apps/mail", json={"role": "owner"}, headers=with_apps)
    assert grants(client, bo["id"]) == {"mail": "owner"}
    client.delete(f"/_hub/users/{bo['id']}/apps/mail", headers=with_apps)
    assert grants(client, bo["id"]) == {"mail": "editor"}  # taking the direct role away leaves the team's


def test_invites_can_put_people_in_teams(
    client: TestClient, with_apps: dict[str, str], mailer: CaptureMailer
) -> None:
    t = team(client, with_apps, "Accounts")
    client.put(f"/_hub/teams/{t['id']}/apps/ledger", json={"role": "user"}, headers=with_apps)
    bo = invite(client, with_apps, "bo@example.com", teams=[t["id"]])
    assert bo["grants"] == {"ledger": "user"} and bo["teams"] == [{"id": t["id"], "name": "Accounts"}]
    missing = client.post(
        "/_hub/users",
        json={"email": "cy@example.com", "teams": ["team_01JNOSUCHTEAM000000000000000"]},
        headers=with_apps,
    )
    assert missing.status_code == 404


def test_team_names_are_unique_and_roles_must_exist(client: TestClient, with_apps: dict[str, str]) -> None:
    t = team(client, with_apps, "Accounts")
    assert client.post("/_hub/teams", json={"name": "accounts"}, headers=with_apps).status_code == 422
    bad = client.put(f"/_hub/teams/{t['id']}/apps/ledger", json={"role": "wizard"}, headers=with_apps)
    assert bad.status_code == 422
    elsewhere = client.put(
        f"/_hub/teams/{t['id']}/people", json={"people": ["usr_01JNOBODY"]}, headers=with_apps
    )
    assert elsewhere.status_code == 422


def test_history_records_team_changes_and_search_finds_teams(
    client: TestClient, with_apps: dict[str, str]
) -> None:
    bo = invite(client, with_apps, "bo@example.com")
    t = team(client, with_apps, "Accounts")
    client.put(f"/_hub/teams/{t['id']}/apps/ledger", json={"role": "user"}, headers=with_apps)
    client.put(f"/_hub/teams/{t['id']}/people", json={"people": [bo["id"]]}, headers=with_apps)
    actions = [e["action"] for e in client.get("/_hub/history", params={"kind": "access"}).json()["data"]]
    assert {"team.created", "team.app_granted", "team.person_added"} <= set(actions)
    found = client.get("/_hub/me/search", params={"q": "accou"}).json()
    assert any(r["type"] == "team" and r["title"] == "Accounts" for r in found["hub"])


def test_only_admins_see_teams(client: TestClient, with_apps: dict[str, str], mailer: CaptureMailer) -> None:
    from tests.conftest import accept_invite

    invite(client, with_apps, "bo@example.com")
    accept_invite(client, mailer, "bo@example.com", "bo's new password")
    assert client.get("/_hub/teams").status_code == 403
