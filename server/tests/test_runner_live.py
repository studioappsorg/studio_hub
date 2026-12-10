"""Iteration 10 for real: the runner keeps its site file in a real shared Caddy.

"Containers" are echo-app processes (no Docker here), but everything else is real: Caddy is
laid out the way studio-edge lays it out, the hub checks every request, its site file is
checked and reloaded the way `studioapps site add` does it, and traffic moves from version 1
to version 2, and stays on 2 when version 3 is broken.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from studiohub import runner
from studiohub.config import Settings
from studiohub.db import connect, transaction
from studiohub.edge import Edge
from tests.test_gateway_live import CADDY, OWNER, ROOT, _free_port, _wait

pytestmark = pytest.mark.skipif(not CADDY, reason="caddy not installed")
REG = "ghcr.io/studioappsorg/"
VERSIONS = {
    f"{REG}echo@sha256:{c * 64}": (v, c == "b") for c, v in (("1", "1.0.0"), ("2", "2.0.0"), ("b", "3.0.0"))
}


class ProcessDocker:
    """Runs each "container" as an echo-app process on its own port."""

    def __init__(self) -> None:
        self.ports: dict[str, int] = {}
        self.images: dict[str, str] = {}
        self.procs: dict[str, subprocess.Popen[bytes]] = {}

    def pull(self, image: str) -> None:
        pass

    def create(
        self, name: str, image: str, env: dict[str, str], binds: list[str], network: str,
        aliases: list[str] | None = None, user: str = "", ports: list[tuple[int, int]] | None = None,
    ) -> None:  # fmt: skip
        self.ports[name], self.images[name] = _free_port(), image

    def start(self, name: str) -> None:
        version, broken = VERSIONS[self.images[name]]
        args = [
            sys.executable,
            str(ROOT / "tools/echo_app.py"),
            "--port",
            str(self.ports[name]),
            "--version",
            version,
        ]
        self.procs[name] = subprocess.Popen(args + (["--broken"] if broken else []))

    def stop(self, name: str) -> None:
        if name in self.procs:
            self.procs.pop(name).terminate()

    def remove(self, name: str) -> None:
        self.stop(name)
        self.ports.pop(name, None)

    def exists(self, name: str) -> bool:
        return name in self.ports

    def exec(self, name: str, command: list[str]) -> tuple[int, str]:
        raise AssertionError("not used: the edge runs Caddy directly here")


@pytest.fixture
def live(tmp_path: Path) -> Iterator[dict[str, Any]]:
    hub_port, gate_port, admin_port = _free_port(), _free_port(), _free_port()
    catalog = tmp_path / "catalog.json"
    catalog.write_text(
        json.dumps([{"slug": "echo", "name": "Echo", "image": f"{REG}echo@sha256:{'1' * 64}"}])
    )
    env = {**os.environ, "STUDIOHUB_DATA_DIR": str(tmp_path / "data"), "STUDIOHUB_JOBS": "0"}
    hub = subprocess.Popen([sys.executable, "-m", "studiohub.cli", "serve", "--port", str(hub_port)], env=env,
                           stderr=subprocess.DEVNULL)  # fmt: skip
    # The shared Caddy's layout: a main file importing the snippets and every app's site file.
    for folder in ("sites", "snippets"):
        (tmp_path / folder).mkdir()
    (tmp_path / "snippets" / "studio.caddy").write_text("(studio) {\n\theader -Server\n}\n")
    main = tmp_path / "Caddyfile"
    main.write_text(f"{{\n\tadmin 127.0.0.1:{admin_port}\n}}\nimport {tmp_path}/snippets/*.caddy\n"
                    f"import {tmp_path}/sites/*.caddy\n")  # fmt: skip
    (tmp_path / "sites" / "studiohub.caddy").write_text(f':{gate_port} {{\n\trespond "starting"\n}}\n')
    caddy = subprocess.Popen([str(CADDY), "run", "--config", str(main), "--adapter", "caddyfile"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # fmt: skip

    def run_caddy(command: str) -> tuple[int, str]:
        args = [str(CADDY), command, "--config", str(main), "--adapter", "caddyfile"]
        args += ["--address", f"127.0.0.1:{admin_port}"] if command == "reload" else []
        done = subprocess.run(args, capture_output=True, text=True, timeout=30)
        return done.returncode, done.stdout + done.stderr

    docker = ProcessDocker()
    try:
        _wait(f"http://127.0.0.1:{hub_port}/_hub/health")
        _wait(f"http://127.0.0.1:{gate_port}/")
        httpx.post(f"http://127.0.0.1:{hub_port}/_hub/setup", json=OWNER).raise_for_status()
        settings = Settings(data_dir=tmp_path / "data", registry=REG, catalog=str(catalog),
                            caddy_site=f":{gate_port}", hub_upstream=f"127.0.0.1:{hub_port}")  # fmt: skip
        r = runner.Runner(settings, docker, upstream_for=lambda c, p: f"http://127.0.0.1:{docker.ports[c]}",
                          write_site=Edge(tmp_path / "sites", run_caddy).writer(),
                          health_timeout=5, poll=0.2)  # fmt: skip
        yield {"settings": settings, "runner": r, "docker": docker, "gate": f"http://127.0.0.1:{gate_port}"}
    finally:
        for name in list(docker.procs):
            docker.stop(name)
        for proc in (caddy, hub):
            proc.terminate()
            proc.wait(timeout=10)


def _run(live: dict[str, Any], kind: str, image: str = "") -> dict[str, str]:
    settings: Settings = live["settings"]
    conn = connect(settings.database_path)
    with transaction(conn):
        install_id = runner.request(conn, kind, "echo", image)
    live["runner"].tick()
    row = dict(conn.execute("SELECT * FROM installs WHERE id = ?", (install_id,)).fetchone())
    conn.close()
    return row


def test_install_update_rollback_through_real_caddy(live: dict[str, Any]) -> None:
    assert _run(live, "install_app", f"{REG}echo@sha256:{'1' * 64}")["status"] == "done"
    browser = httpx.Client(base_url=live["gate"], follow_redirects=False)
    csrf = browser.post("/_hub/login", json={"email": OWNER["email"], "password": OWNER["password"]}).json()[
        "csrf_token"
    ]
    me = browser.get("/_hub/session").json()["user"]
    browser.put(f"/_hub/users/{me['id']}/apps/echo", json={"role": "owner"}, headers={"X-CSRF-Token": csrf})
    assert browser.get("/echo/x").json()["version"] == "1.0.0"

    assert _run(live, "update_app", f"{REG}echo@sha256:{'2' * 64}")["status"] == "done"
    assert browser.get("/echo/x").json()["version"] == "2.0.0"
    assert list(live["docker"].procs) == ["echo-222222222222"]  # the old one is gone

    broken = _run(live, "update_app", f"{REG}echo@sha256:{'b' * 64}")
    assert broken["status"] == "failed"
    assert browser.get("/echo/x").json()["version"] == "2.0.0"  # still the working one

    assert _run(live, "remove_app")["status"] == "done"
    gone = browser.get("/echo/x", headers={"Accept": "text/html"})
    assert "version" not in gone.text  # the app no longer answers: the hub's own "not found" page does


def test_an_apps_own_host_names_are_a_valid_caddyfile(tmp_path: Path) -> None:
    """Inbox's mail.<domain> block (the catalog's `hosts`), checked by Caddy itself."""
    from studiohub.gateway import caddyfile

    (tmp_path / "studio.caddy").write_text("(studio) {\n\theader -Server\n}\n")
    site = caddyfile(
        [],
        site="studio.acme.example",
        hub="127.0.0.1:8090",
        snippet="studiohub",
        hosts=[("mail.acme.example, autoconfig.acme.example", "http://inbox-1:8080")],
    )
    main = tmp_path / "Caddyfile"
    main.write_text(f"import {tmp_path}/studio.caddy\n{site}")
    done = subprocess.run([str(CADDY), "adapt", "--config", str(main), "--adapter", "caddyfile"],
                          capture_output=True, text=True, timeout=30)  # fmt: skip
    assert done.returncode == 0, done.stderr
    adapted = json.loads(done.stdout)
    assert "mail.acme.example" in json.dumps(adapted) and "inbox-1:8080" in json.dumps(adapted)
