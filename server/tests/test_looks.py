"""Each person's own look (Appearance)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from .conftest import CaptureMailer, accept_invite

LOOK = {"mode": "dark", "light": "mist", "dark": "charcoal", "accent": "f58220", "buttons": "right"}


def test_the_standard_look_until_someone_chooses(client: TestClient, owner: dict[str, str]) -> None:
    assert client.get("/_hub/me/look").json() == {"look": None}
    assert client.get("/_hub/session").json()["look"] is None


def test_choosing_and_going_back(client: TestClient, owner: dict[str, str]) -> None:
    assert client.put("/_hub/me/look", json=LOOK, headers=owner).json() == {"look": LOOK}
    assert client.get("/_hub/session").json()["look"] == LOOK
    switched = client.patch("/_hub/me/look", json={"mode": "light"}, headers=owner).json()
    assert switched == {"look": {**LOOK, "mode": "light"}}
    assert client.delete("/_hub/me/look", headers=owner).status_code == 204
    assert client.get("/_hub/me/look").json() == {"look": None}


def test_each_person_has_their_own(client: TestClient, owner: dict[str, str], mailer: CaptureMailer) -> None:
    client.put("/_hub/me/look", json=LOOK, headers=owner)
    invited = client.post(
        "/_hub/users", json={"email": "bo@example.com", "name": "Bo", "role": "user"}, headers=owner
    )
    assert invited.status_code in (200, 201), invited.text
    theirs = accept_invite(client, mailer, "bo@example.com", "a long enough password")
    assert client.get("/_hub/me/look").json() == {"look": None}
    # An ordinary user can choose too.
    mine = {**LOOK, "accent": "app", "buttons": "left"}
    assert client.put("/_hub/me/look", json=mine, headers=theirs).json() == {"look": mine}


@pytest.mark.parametrize(
    "wrong",
    [{"accent": "orange"}, {"accent": "#f58220"}, {"accent": "f58220}"}, {"dark": "linen"}, {"mode": "x"}],
)
def test_only_real_choices(client: TestClient, owner: dict[str, str], wrong: dict[str, str]) -> None:
    assert client.put("/_hub/me/look", json={**LOOK, **wrong}, headers=owner).status_code == 422


def test_needs_signing_in_and_the_security_token(client: TestClient, owner: dict[str, str]) -> None:
    assert client.put("/_hub/me/look", json=LOOK).status_code == 403
    client.cookies.clear()
    assert client.get("/_hub/me/look").status_code == 401


def test_apps_get_the_look_with_the_bar(client: TestClient) -> None:
    script = client.get("/_hub/bar.js").text
    assert script.index("window.StudioLook =") < script.index("studiohub-bar")
    assert client.get("/_hub/look.js").status_code == 200
