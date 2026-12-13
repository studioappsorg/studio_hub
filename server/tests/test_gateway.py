"""The hub's side of the gateway check, called the way Caddy's forward_auth calls it."""

from __future__ import annotations

import sqlite3
from typing import Any
from urllib.parse import unquote

from fastapi.testclient import TestClient

from studiohub import apps
from studiohub.config import Settings
from studiohub.db import connect, transaction
from studiohub.gateway import caddyfile
from tests.conftest import OWNER, CaptureMailer, accept_invite, sign_in

ECHO = {
    "slug": "echo",
    "name": "Echo",
    "roles": [{"id": "owner", "name": "Owner"}, {"id": "viewer", "name": "Viewer"}],
    "default_role": "viewer",
    "public_paths": ["/public/"],
}


def ask(client: TestClient, uri: str, method: str = "GET", page: bool = True, **headers: str) -> Any:
    sent = {"X-Forwarded-Method": method, "X-Forwarded-Uri": uri, **headers}
    if page:
        sent["Accept"] = "text/html,application/xhtml+xml"
    return client.get("/_hub/auth", headers=sent, follow_redirects=False)


def add_echo(settings: Settings) -> None:
    conn = connect(settings.database_path)
    with transaction(conn):
        account = conn.execute("SELECT id FROM accounts").fetchone()["id"]
        apps.enable(
            conn, account, apps.register(conn, apps.Manifest.model_validate(ECHO), "http://127.0.0.1:9009")
        )
    conn.close()


def test_granted_user_gets_headers(client: TestClient, owner: dict[str, str], settings: Settings) -> None:
    add_echo(settings)
    me = client.get("/_hub/session").json()["user"]
    client.put(f"/_hub/users/{me['id']}/apps/echo", json={"role": "owner"}, headers=owner)
    response = ask(client, "/echo/some/page?x=1")
    assert response.status_code == 200
    h = response.headers
    assert h["x-studio-account"] == "acme-bakery"
    assert h["x-studio-user"] == me["id"]
    assert h["x-studio-email"] == "ada@example.com"
    assert unquote(h["x-studio-name"]) == "Ada Owner"
    assert h["x-studio-role"] == "owner"
    assert h["x-studio-csrf"] == owner["X-CSRF-Token"]


def test_signed_out_page_redirects_to_sign_in(
    client: TestClient, owner: dict[str, str], settings: Settings
) -> None:
    add_echo(settings)
    client.cookies.clear()
    response = ask(client, "/echo/reports?month=11")
    assert response.status_code == 302
    assert response.headers["location"] == "/?next=/echo/reports%3Fmonth%3D11"
    assert ask(client, "/echo/data.json", page=False).status_code == 401


def test_no_grant_means_no_access(client: TestClient, owner: dict[str, str], settings: Settings) -> None:
    add_echo(settings)
    response = ask(client, "/echo/")
    assert response.status_code == 302 and response.headers["location"] == "/no-access?app=Echo"
    assert ask(client, "/echo/x", page=False).status_code == 403
    assert "x-studio-user" not in response.headers


def test_unknown_app_is_not_found(client: TestClient, owner: dict[str, str]) -> None:
    assert ask(client, "/nothing/").status_code == 404


def test_public_paths_pass_without_identity(
    client: TestClient, owner: dict[str, str], settings: Settings
) -> None:
    add_echo(settings)
    client.cookies.clear()
    response = ask(client, "/echo/public/unsubscribe/abc", method="POST", page=False)
    assert response.status_code == 200
    studio = {k: v for k, v in response.headers.items() if k.startswith("x-studio-")}
    assert studio["x-studio-account"] == "acme-bakery"
    assert all(v == "" for k, v in studio.items() if not k.startswith("x-studio-account"))


def test_changes_need_the_csrf_token(client: TestClient, owner: dict[str, str], settings: Settings) -> None:
    add_echo(settings)
    me = client.get("/_hub/session").json()["user"]
    client.put(f"/_hub/users/{me['id']}/apps/echo", json={"role": "viewer"}, headers=owner)
    assert ask(client, "/echo/save", method="POST", page=False).status_code == 403
    bad = ask(client, "/echo/save", method="POST", page=False, **{"X-CSRF-Token": "nope"})
    assert bad.status_code == 403
    good = ask(client, "/echo/save", method="POST", page=False, **{"X-CSRF-Token": owner["X-CSRF-Token"]})
    assert good.status_code == 200


def test_removed_grant_blocks_at_once(
    client: TestClient, owner: dict[str, str], settings: Settings, mailer: CaptureMailer
) -> None:
    add_echo(settings)
    bo = client.post(
        "/_hub/users",
        json={"email": "bo@example.com", "grants": [{"app": "echo", "role": "viewer"}]},
        headers=owner,
    ).json()
    accept_invite(client, mailer, "bo@example.com", "bo's good password")
    assert ask(client, "/echo/").status_code == 200
    bo_cookies = dict(client.cookies)
    headers = sign_in(client, OWNER["email"], OWNER["password"])
    client.delete(f"/_hub/users/{bo['id']}/apps/echo", headers=headers)
    client.cookies.clear()
    client.cookies.update(bo_cookies)
    assert ask(client, "/echo/").status_code == 302


def test_caddyfile_routes_each_app_through_the_check(owner: dict[str, str], settings: Settings) -> None:
    add_echo(settings)
    conn = connect(settings.database_path)
    rows: list[sqlite3.Row] = conn.execute("SELECT * FROM apps").fetchall()
    conn.close()
    text = caddyfile(rows, site=":8000", hub="127.0.0.1:8090")
    assert "request_header -X-Studio-*" in text
    assert "handle /echo/* {" in text and "forward_auth 127.0.0.1:8090" in text
    assert "reverse_proxy 127.0.0.1:9009" in text
    assert "copy_headers X-Studio-Account " in text


def test_scripts_with_an_api_key_reach_api_paths(
    client: TestClient, owner: dict[str, str], settings: Settings
) -> None:
    conn = connect(settings.database_path)
    with transaction(conn):
        account = conn.execute("SELECT id FROM accounts").fetchone()["id"]
        manifest = {**ECHO, "api_paths": ["/api/v1/"]}
        apps.enable(conn, account, apps.register(conn, apps.Manifest.model_validate(manifest), "http://e:1"))
    conn.close()
    client.cookies.clear()
    key = {"Authorization": "Bearer ms_live_123"}
    response = ask(client, "/echo/api/v1/lists", method="POST", page=False, **key)
    assert response.status_code == 200  # no CSRF needed: no cookies are involved
    assert response.headers["x-studio-account"] == "acme-bakery"
    assert response.headers["x-studio-user"] == ""
    # An API key only opens the API paths, not the rest of the app.
    assert ask(client, "/echo/settings", page=False, **key).status_code == 401


def test_hub_only_endpoints_are_never_reachable(
    client: TestClient, owner: dict[str, str], settings: Settings
) -> None:
    add_echo(settings)
    me = client.get("/_hub/session").json()["user"]
    client.put(f"/_hub/users/{me['id']}/apps/echo", json={"role": "owner"}, headers=owner)
    assert ask(client, "/echo/_studio/manifest").status_code == 404
    assert (
        ask(client, "/echo/_studio/accounts/acme-bakery/users/x", method="PUT", page=False).status_code == 404
    )


def test_public_paths_carry_the_account_only(
    client: TestClient, owner: dict[str, str], settings: Settings
) -> None:
    add_echo(settings)
    client.cookies.clear()
    headers = ask(client, "/echo/public/x", page=False).headers
    assert headers["x-studio-account"] == "acme-bakery" and headers["x-studio-user"] == ""


def test_bar_script_and_styles(client: TestClient) -> None:
    js = client.get("/_hub/bar.js")
    assert js.status_code == 200 and js.headers["content-type"].startswith("text/javascript")
    assert "studiohub-bar" in js.text
    # The right-hand end is icons, each with words for pointing at and for reading out.
    for words in ("'Appearance'", "'Your account'", "'Sign out'"):
        assert words in js.text
    assert "setAttribute('aria-label', words)" in js.text
    # Its styles come with it: without them, the icons flash up as big as the window.
    assert 'window.StudioBarStyles = "' in js.text and "bar.css'" not in js.text
    css = client.get("/_hub/bar.css")
    assert css.headers["content-type"].startswith("text/css")
    # Apps take the bar's height off their full-height layouts with this variable.
    assert "setProperty('--studiohub-bar'" in js.text
    assert ":root.studiohub { --studiohub-bar: 35px; }" in css.text


def test_a_public_path_without_its_last_slash(
    client: TestClient, owner: dict[str, str], settings: Settings
) -> None:
    """People type /members/my: it's as public as /members/my/, but not /members/myself."""
    add_echo(settings)
    client.cookies.clear()
    assert ask(client, "/echo/public").status_code == 200
    assert ask(client, "/echo/publicity").status_code == 302  # to the hub's sign-in
