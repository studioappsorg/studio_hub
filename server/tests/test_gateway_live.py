"""The whole gateway, for real: Caddy in front, StudioHub checking, the echo app behind.

Runs when a `caddy` binary is on PATH (or STUDIOHUB_CADDY points at one); skipped otherwise.
This is iteration 3's test: a granted user sees their headers at /echo, an ungranted user
gets "no access", a signed-out user is sent to sign in, and forged headers never arrive.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]
CADDY = os.environ.get("STUDIOHUB_CADDY") or shutil.which("caddy")
pytestmark = pytest.mark.skipif(not CADDY, reason="caddy not installed")

OWNER = {
    "business_name": "Acme Bakery",
    "username": "acme-bakery",
    "name": "Ada Owner",
    "email": "ada@example.com",
    "password": "correct horse battery",
}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait(url: str) -> None:
    for _ in range(100):
        try:
            httpx.get(url, timeout=0.5)
            return
        except httpx.HTTPError:
            time.sleep(0.1)
    raise RuntimeError(f"{url} never came up")


@pytest.fixture(scope="module")
def stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, Any]]:
    tmp = tmp_path_factory.mktemp("live")
    hub_port, echo_port, gate_port = _free_port(), _free_port(), _free_port()
    env = {
        **os.environ,
        "STUDIOHUB_DATA_DIR": str(tmp / "data"),
        "STUDIOHUB_BASE_URL": f"http://127.0.0.1:{gate_port}",
    }
    cli = [sys.executable, "-m", "studiohub.cli"]
    procs = [
        subprocess.Popen([*cli, "serve", "--port", str(hub_port)], env=env, stderr=subprocess.DEVNULL),
        subprocess.Popen([sys.executable, str(ROOT / "tools/echo_app.py"), "--port", str(echo_port)]),
    ]
    try:
        _wait(f"http://127.0.0.1:{hub_port}/_hub/health")
        _wait(f"http://127.0.0.1:{echo_port}/")
        # Set up the account directly on the hub, then register the echo app.
        httpx.post(f"http://127.0.0.1:{hub_port}/_hub/setup", json=OWNER).raise_for_status()
        subprocess.run(
            [*cli, "register-app", "--manifest", str(ROOT / "tools/echo.manifest.json"),
             "--upstream", f"http://127.0.0.1:{echo_port}", "--all"],
            env=env, check=True, capture_output=True,
        )  # fmt: skip
        generated = subprocess.run(
            [*cli, "caddyfile", "--site", f":{gate_port}", "--hub", f"127.0.0.1:{hub_port}"],
            env=env, check=True, capture_output=True, text=True,
        ).stdout  # fmt: skip
        caddyfile = tmp / "Caddyfile"
        caddyfile.write_text("{\n\tadmin off\n}\n" + generated)
        procs.append(
            subprocess.Popen([str(CADDY), "run", "--config", str(caddyfile), "--adapter", "caddyfile"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        )  # fmt: skip
        gate = f"http://127.0.0.1:{gate_port}"
        _wait(f"{gate}/_hub/health")
        yield {"gate": gate, "hub": f"http://127.0.0.1:{hub_port}"}
    finally:
        for proc in procs:
            proc.terminate()
        for proc in procs:
            proc.wait(timeout=10)


def _signed_in(gate: str, email: str, password: str) -> tuple[httpx.Client, str]:
    client = httpx.Client(base_url=gate, follow_redirects=False)
    response = client.post("/_hub/login", json={"email": email, "password": password})
    response.raise_for_status()
    return client, str(response.json()["csrf_token"])


PAGE = {"Accept": "text/html"}
FORGED = {"X-Studio-User": "usr_FORGED", "X-Studio-Role": "owner", "X-Studio-Account": "someone-else"}


def test_granted_user_sees_their_headers(stack: dict[str, Any]) -> None:
    owner, csrf = _signed_in(stack["gate"], OWNER["email"], OWNER["password"])
    me = owner.get("/_hub/session").json()["user"]
    owner.put(f"/_hub/users/{me['id']}/apps/echo", json={"role": "viewer"},
              headers={"X-CSRF-Token": csrf}).raise_for_status()  # fmt: skip

    response = owner.get("/echo/hello", headers={**PAGE, **FORGED})
    assert response.status_code == 200
    seen = response.json()
    assert seen["path"] == "/echo/hello"  # the app sees its own base path
    studio = {k.lower(): v for k, v in seen["studio"].items()}
    assert studio["x-studio-user"] == me["id"]  # the real one, not the forged one
    assert studio["x-studio-role"] == "viewer"
    assert studio["x-studio-account"] == "acme-bakery"
    assert "usr_FORGED" not in json.dumps(seen)

    # Changes need the CSRF token; the gateway checks it before the app sees anything.
    assert owner.post("/echo/save", content="x").status_code == 403
    saved = owner.post("/echo/save", content="x", headers={"X-CSRF-Token": csrf})
    assert saved.status_code == 200 and saved.json()["body"] == "x"


def test_ungranted_user_gets_no_access(stack: dict[str, Any]) -> None:
    owner, csrf = _signed_in(stack["gate"], OWNER["email"], OWNER["password"])
    me = owner.get("/_hub/session").json()["user"]
    owner.delete(f"/_hub/users/{me['id']}/apps/echo", headers={"X-CSRF-Token": csrf})
    response = owner.get("/echo/", headers=PAGE)
    assert response.status_code == 302
    assert response.headers["location"] == "/no-access?app=Echo"


def test_signed_out_is_sent_to_sign_in(stack: dict[str, Any]) -> None:
    anon = httpx.Client(base_url=stack["gate"], follow_redirects=False)
    response = anon.get("/echo/reports", headers=PAGE)
    assert response.status_code == 302 and response.headers["location"] == "/?next=/echo/reports"
    assert anon.get("/echo/data.json").status_code == 401
    assert anon.get("/echo", headers=PAGE).headers["location"] == "/echo/"


def test_forged_headers_never_reach_the_app(stack: dict[str, Any]) -> None:
    anon = httpx.Client(base_url=stack["gate"])
    response = anon.post("/echo/public/hook", content="{}", headers=FORGED)
    assert response.status_code == 200
    # Only the account; no person, and nothing forged.
    studio = {k.lower(): v for k, v in response.json()["studio"].items()}
    assert studio["x-studio-account"] == "acme-bakery"
    assert all(v == "" for k, v in studio.items() if not k.startswith("x-studio-account"))
