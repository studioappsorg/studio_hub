from __future__ import annotations

import stat

from fastapi.testclient import TestClient

from studiohub import __version__
from studiohub.config import Settings
from studiohub.db import connect
from studiohub.keys import ensure_signing_key, signing_keys


def test_health(client: TestClient) -> None:
    response = client.get("/_hub/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__}


def test_web_app_served_for_app_routes(client: TestClient) -> None:
    for path in ("/", "/account", "/account/users"):
        response = client.get(path)
        assert response.status_code == 200
        assert "StudioHub" in response.text


def test_unknown_hub_path_is_problem_json(client: TestClient) -> None:
    response = client.get("/_hub/nothing-here")
    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"


def test_first_start_creates_layout(client: TestClient, settings: Settings) -> None:
    assert settings.database_path == settings.data_dir / "_hub" / "hub.db"
    assert settings.database_path.is_file()
    conn = connect(settings.database_path)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    install = conn.execute("SELECT install_id FROM install").fetchone()
    assert install["install_id"].startswith("hub_")
    conn.close()


def test_signing_key_created_private_and_stable(client: TestClient, settings: Settings) -> None:
    keys = signing_keys(settings)
    assert len(keys) == 1
    path = settings.keys_dir / f"{keys[0].kid}.pem"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(settings.keys_dir.stat().st_mode) == 0o700
    # A restart reuses the key instead of making a new one.
    assert ensure_signing_key(settings).kid == keys[0].kid
    jwk = keys[0].jwk()
    assert jwk["kty"] == "OKP" and jwk["crv"] == "Ed25519" and jwk["kid"] == keys[0].kid
