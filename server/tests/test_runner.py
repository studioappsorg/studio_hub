"""Iteration 10: the runner installs, updates and removes apps itself."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from studiohub import runner
from studiohub.app import create_app
from studiohub.config import Settings
from studiohub.db import connect, transaction
from studiohub.docker import FakeDocker
from tests.conftest import OWNER, CaptureMailer, accept_invite

REG = "ghcr.io/studioappsorg/"
V1 = f"{REG}echo@sha256:{'1' * 64}"
V2 = f"{REG}echo@sha256:{'2' * 64}"
BROKEN = f"{REG}echo@sha256:{'b' * 64}"
ECHO = json.loads((Path(__file__).resolve().parents[2] / "tools" / "echo.manifest.json").read_text())


class FakeApps:
    """Answers health and manifest checks for the containers the fake Docker starts."""

    def __init__(self, docker: FakeDocker) -> None:
        self.docker = docker

    def __call__(self, url: str) -> tuple[int, bytes]:
        container = url.split("://", 1)[1].split(":", 1)[0]
        running = self.docker.containers.get(container)
        if running is None or not running.running:
            return 0, b""
        version = {V1: "1.0.0", V2: "2.0.0"}.get(running.image, "3.0.0")
        if url.endswith("/_studio/health"):
            return (500, b"{}") if running.image == BROKEN else (200, b'{"status":"ok"}')
        if url.endswith("/_studio/manifest"):
            return 200, json.dumps({**ECHO, "version": version}).encode()
        if url.endswith("/_hub/health"):
            return 200, b'{"status":"ok"}'
        return 404, b""


@pytest.fixture
def server(settings: Settings, tmp_path: Path) -> Settings:
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps([{"slug": "echo", "name": "Echo", "image": V1, "port": 9009,
                                    "env": {"ECHO_URL": "{public_url}/{slug}"}}]))  # fmt: skip
    return dataclasses.replace(
        settings,
        registry=REG,
        catalog=str(catalog),
        caddy_site="http://203.0.113.10",
        hub_upstream="studiohub-app:8090",
        app_hub_url="http://studiohub-app:8090",
        host_data_dir="/opt/studioapps/studiohub/data",
        edge_sites_dir="/edge/sites",
        host_edge_sites="/opt/studioapps/edge/sites",
    )


@pytest.fixture
def made(server: Settings, mailer: CaptureMailer) -> tuple[TestClient, dict[str, str]]:
    client = TestClient(create_app(server, mailer=mailer))
    client.__enter__()
    headers = {"X-CSRF-Token": client.post("/_hub/setup", json=OWNER).json()["csrf_token"]}
    return client, headers


def make_runner(settings: Settings) -> tuple[runner.Runner, FakeDocker, list[str], list[str]]:
    docker = FakeDocker()
    loads: list[str] = []
    exits: list[str] = []
    r = runner.Runner(settings, docker, get=FakeApps(docker), write_site=loads.append,
                      exit_process=lambda: exits.append("exit"), health_timeout=0.3, poll=0.05)  # fmt: skip
    return r, docker, loads, exits


def queue(settings: Settings, kind: str, slug: str = "echo", image: str = "") -> str:
    conn = connect(settings.database_path)
    with transaction(conn):
        install_id = runner.request(conn, kind, slug, image)
    conn.close()
    return install_id


def job(settings: Settings, install_id: str) -> dict[str, str]:
    conn = connect(settings.database_path)
    row = dict(conn.execute("SELECT * FROM installs WHERE id = ?", (install_id,)).fetchone())
    conn.close()
    return row


def app_row(settings: Settings) -> dict[str, str]:
    conn = connect(settings.database_path)
    row = dict(conn.execute("SELECT * FROM apps WHERE slug = 'echo'").fetchone())
    conn.close()
    return row


def test_only_pinned_images_from_our_registry(server: Settings, tmp_path: Path) -> None:
    runner.check_image(server, V1)
    for bad in ("docker.io/evil/echo@sha256:" + "1" * 64, f"{REG}echo:latest", f"{REG}echo@sha256:abc"):
        with pytest.raises(runner.RefusedImage):
            runner.check_image(server, bad)
    with pytest.raises(runner.RefusedImage):
        runner.check_image(dataclasses.replace(server, registry=""), V1)
    log = tmp_path / "verified"
    ok = dataclasses.replace(server, image_verify_command=f"echo {{image}} >> {log}")
    runner.check_image(ok, V1)
    assert V1 in log.read_text()
    with pytest.raises(runner.RefusedImage):
        runner.check_image(dataclasses.replace(server, image_verify_command="false"), V1)


def test_done_when_install_update_and_rollback(
    server: Settings, made: tuple[TestClient, dict[str, str]]
) -> None:
    """Install from the hub, update to a new version, and a broken version rolls back by itself."""
    client, owner = made
    r, docker, loads, _ = make_runner(server)

    assert client.get("/_hub/server/catalog").json()["data"][0]["installed"] is False
    installing = client.post(
        "/_hub/server/installs", json={"type": "install_app", "slug": "echo"}, headers=owner
    )
    assert installing.status_code == 202
    assert client.post("/_hub/server/installs", json={"type": "install_app", "slug": "echo"},
                       headers=owner).status_code == 409  # fmt: skip
    assert r.tick() is True
    done = job(server, installing.json()["id"])
    assert done["status"] == "done", done["log"]
    container = docker.containers["echo-111111111111"]
    assert container.running and container.binds == ["/opt/studioapps/studiohub/data:/data"]
    assert container.network == "studioapps"
    # Apps believe X-Studio-* headers only from the shared Caddy's fixed address.
    assert container.env["STUDIO_GATEWAY_IPS"] == "172.31.250.2"
    assert container.env["STUDIO_HUB"] == "on" and container.env["STUDIO_BASE_PATH"] == "/echo"
    assert container.env["STUDIO_HUB_URL"] == "http://studiohub-app:8090"
    assert container.env["ECHO_URL"] == "http://localhost:8090/echo"
    # The credential handed to the container is the one the hub accepts.
    stored = app_row(server)
    assert (
        stored["credential_hash"]
        == hashlib.sha256(container.env["STUDIO_APP_CREDENTIAL"].encode()).hexdigest()
    )
    assert stored["upstream"] == "http://echo-111111111111:9009" and stored["image"] == V1
    assert "handle /echo/* {" in loads[-1] and "reverse_proxy echo-111111111111:9009" in loads[-1]
    # A site block for the shared Caddy: no global options, the edge's shared settings, the hub's address.
    assert "\nhttp://203.0.113.10 {\n\timport studio studiohub\n" in loads[-1] and "admin" not in loads[-1]
    assert [a["slug"] for a in client.get("/_hub/apps").json()["data"]] == ["echo"]

    # Update to 2.0.0: started beside the old one, switched, old one removed.
    update = queue(server, "update_app", image=V2)
    r.tick()
    assert job(server, update)["status"] == "done"
    assert set(docker.containers) == {"echo-222222222222"}
    assert app_row(server)["version"] == "2.0.0" and app_row(server)["previous_image"] == V1
    assert "reverse_proxy echo-222222222222:9009" in loads[-1]

    # A broken version: removed, the working one carries on, routes untouched.
    routes_before = len(loads)
    broken = queue(server, "update_app", image=BROKEN)
    r.tick()
    failed = job(server, broken)
    assert failed["status"] == "failed" and "old one was kept" in failed["log"]
    assert set(docker.containers) == {"echo-222222222222"} and docker.containers["echo-222222222222"].running
    assert app_row(server)["image"] == V2 and len(loads) == routes_before


def test_unhealthy_install_is_cleaned_up(server: Settings, made: tuple[TestClient, dict[str, str]]) -> None:
    r, docker, _, _ = make_runner(server)
    attempt = queue(server, "install_app", image=BROKEN)
    r.tick()
    assert job(server, attempt)["status"] == "failed"
    assert docker.containers == {}


def test_remove_keeps_data(server: Settings, made: tuple[TestClient, dict[str, str]]) -> None:
    r, docker, loads, _ = make_runner(server)
    queue(server, "install_app", image=V1)
    r.tick()
    removal = queue(server, "remove_app")
    r.tick()
    assert job(server, removal)["status"] == "done" and "data is kept" in job(server, removal)["log"]
    assert docker.containers == {} and "/echo/" not in loads[-1]
    assert app_row(server)["status"] == "disabled"
    conn = connect(server.database_path)
    assert conn.execute("SELECT COUNT(*) FROM jobs WHERE type = 'deprovision'").fetchone()[0] == 1
    conn.close()


def test_hub_updates_itself(server: Settings, made: tuple[TestClient, dict[str, str]]) -> None:
    r, docker, loads, exits = make_runner(server)
    hub_image = f"{REG}studiohub@sha256:{'c' * 64}"
    update = queue(server, "update_hub", slug="", image=hub_image)
    r.tick()
    assert job(server, update)["status"] == "done"
    new = docker.containers["studiohub-cccccccccccc"]
    assert "/var/run/docker.sock:/var/run/docker.sock" in new.binds
    assert "/opt/studioapps/edge/sites:/edge/sites" in new.binds  # so it can keep its site file
    assert new.network == "studioapps" and new.aliases == ["studiohub-app"]  # apps still find it
    assert "reverse_proxy studiohub-cccccccccccc:8090" in loads[-1]
    time.sleep(2.3)
    assert exits == ["exit"]  # the old hub stops once the new one has taken over


def test_only_owners_on_self_hosted_servers(
    server: Settings, made: tuple[TestClient, dict[str, str]], mailer: CaptureMailer
) -> None:
    client, owner = made
    client.post("/_hub/users", json={"email": "cy@example.com", "role": "admin"}, headers=owner)
    admin = accept_invite(client, mailer, "cy@example.com", "cy's good password")
    assert client.get("/_hub/server/catalog").status_code == 403
    assert client.post("/_hub/server/installs", json={"type": "install_app", "slug": "echo"},
                       headers=admin).status_code == 403  # fmt: skip
    hosted = dataclasses.replace(server, hosted=True, base_url="http://studio.test")
    with TestClient(create_app(hosted)) as other:
        assert other.get("/_hub/server/catalog").status_code in (401, 404)


def test_routes_go_into_the_shared_caddy(server: Settings, made: tuple[TestClient, dict[str, str]]) -> None:
    """Without a write_site of its own, the runner writes studiohub.caddy and has the edge check it."""
    r, docker, _, _ = make_runner(server)
    sites = Path(server.data_dir) / "edge-sites"
    sites.mkdir()
    edged = dataclasses.replace(server, edge_sites_dir=str(sites))
    real = runner.Runner(edged, docker, get=FakeApps(docker), health_timeout=0.3, poll=0.05)
    queue(edged, "install_app", image=V1)
    real.tick()
    assert "handle /echo/* {" in (sites / "studiohub.caddy").read_text()
    checks = [c for c in docker.calls if c.startswith("exec ")]
    assert checks == [
        "exec studioapps-edge caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile",
        "exec studioapps-edge caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile",
    ]
    # Once the hub has a name, the server's IP sends people on to it.
    named = dataclasses.replace(edged, caddy_site="studio.acme.example", public_ip="203.0.113.10")
    conn = connect(server.database_path)
    text = runner.routes_config(named, conn)
    conn.close()
    assert text.startswith("# Written by StudioHub") and "\nstudio.acme.example {\n" in text
    assert "http://203.0.113.10 {\n\tredir https://studio.acme.example{uri} 308\n}" in text
    assert r.write_site is not None


def test_no_shared_caddy_means_routes_are_left_alone(server: Settings) -> None:
    plain = dataclasses.replace(server, edge_sites_dir="")
    assert runner.Runner(plain, FakeDocker()).write_site is None


def test_install_gives_the_owner_access(server: Settings, made: tuple[TestClient, dict[str, str]]) -> None:
    client, _ = made
    r, _docker, _, _ = make_runner(server)
    queue(server, "install_app", image=V1)
    r.tick()
    me = client.get("/_hub/session").json()["user"]
    conn = connect(server.database_path)
    role = conn.execute(
        "SELECT g.role FROM grants g JOIN apps a ON a.id = g.app_id WHERE g.user_id = ? AND a.slug = 'echo'",
        (me["id"],),
    ).fetchone()
    conn.close()
    assert role is not None and role["role"] == "owner"  # Echo's manifest has an owner role
    assert (server.data_dir / "_apps" / "echo").is_dir()  # the app's own folder, for what isn't an account's


def test_the_catalog_comes_from_its_address(
    server: Settings, made: tuple[TestClient, dict[str, str]]
) -> None:
    client, owner = made
    published = [
        {"slug": "echo", "name": "Echo", "image": V2, "version": "2.0.0", "port": 9009},
        {"slug": "evil", "name": "Evil", "image": "docker.io/evil/app@sha256:" + "e" * 64},
        {"slug": "_hub", "name": "Hub", "image": V1},
        {"slug": "loose", "name": "Loose", "image": f"{REG}loose:latest"},
    ]
    fetched: list[str] = []

    def fetch(url: str) -> bytes:
        fetched.append(url)
        return json.dumps(published).encode()

    online = dataclasses.replace(server, catalog_url="https://getstudioapps.test/catalog.json")
    assert runner.refresh_catalog(online, fetch) == 1  # only Echo passes the image checks
    assert fetched == ["https://getstudioapps.test/catalog.json"]
    assert [e["slug"] for e in runner.catalog(online)] == ["echo"]
    assert runner.catalog_is_stale(online) is False
    assert runner.catalog_is_stale(dataclasses.replace(online, catalog_every_hours=0)) is True
    assert runner.catalog_is_stale(server) is False  # no address: the file is left alone

    # A catalog where nothing passes keeps the old one.
    published[:] = published[1:]
    with pytest.raises(ValueError, match="old one was kept"):
        runner.refresh_catalog(online, fetch)
    assert [e["slug"] for e in runner.catalog(online)] == ["echo"]
    with pytest.raises(RuntimeError, match="https"):
        runner.refresh_catalog(dataclasses.replace(online, catalog_url="http://example.test/c.json"), fetch)

    # Owners can check now, from Account > Apps.
    published[:] = [{"slug": "echo", "name": "Echo", "image": V1, "version": "1.0.0"}]
    with TestClient(create_app(online)) as hub:
        hub.app.state.catalog_fetch = fetch  # type: ignore[attr-defined]
        csrf = hub.post("/_hub/login", json={"email": OWNER["email"], "password": OWNER["password"]}).json()[
            "csrf_token"
        ]
        checked = hub.post("/_hub/server/catalog/refresh", headers={"X-CSRF-Token": csrf}).json()
        assert checked["refreshable"] is True and checked["data"][0]["version"] == "1.0.0"
    assert client.get("/_hub/server/catalog").json()["refreshable"] is False
    del owner


def _offer_hub(server: Settings, version: str, image: str) -> None:
    """Put a StudioHub entry in the catalog file, beside the apps, as a refresh would."""
    path = Path(server.catalog)
    entries = [e for e in json.loads(path.read_text()) if e.get("kind") != "hub"]
    path.write_text(json.dumps([*entries, {"slug": "_hub", "kind": "hub", "name": "StudioHub",
                                           "version": version, "image": image}]))  # fmt: skip


def test_the_catalog_offers_studiohub_but_never_as_an_app(server: Settings) -> None:
    hub_image = f"{REG}studiohub@sha256:{'d' * 64}"
    published = [
        {"slug": "echo", "name": "Echo", "image": V1},
        {"slug": "_hub", "kind": "hub", "name": "StudioHub", "version": "9.0.0", "image": hub_image},
    ]
    online = dataclasses.replace(server, catalog_url="https://getstudioapps.test/catalog.json")
    assert runner.refresh_catalog(online, lambda url: json.dumps(published).encode()) == 1
    assert [e["slug"] for e in runner.catalog(online)] == ["echo"]
    hub = runner.hub_release(online)
    assert hub is not None and hub["version"] == "9.0.0"
    # Its image passes the same checks as an app's: a StudioHub from elsewhere is left out.
    published[1]["image"] = "docker.io/someone/studiohub:latest"
    runner.refresh_catalog(online, lambda url: json.dumps(published).encode())
    assert runner.hub_release(online) is None


def test_versions_compare_as_numbers() -> None:
    assert runner.newer("0.1.10", "0.1.9") and runner.newer("1.0.0", "0.9.9")
    assert (
        not runner.newer("0.1.3", "0.1.3")
        and not runner.newer("", "0.1.0")
        and not runner.newer("0.1.2", "0.1.3")
    )


def test_owners_update_studiohub_from_the_apps_screen(
    server: Settings, made: tuple[TestClient, dict[str, str]]
) -> None:
    from studiohub import __version__

    client, owner = made
    status = client.get("/_hub/server/hub").json()
    assert (
        status["version"] == __version__ and status["latest"] is None and status["update_available"] is False
    )
    assert status["updates"] == "notify"
    assert client.post("/_hub/server/hub/update", headers=owner).status_code == 409  # nothing newer

    hub_image = f"{REG}studiohub@sha256:{'e' * 64}"
    _offer_hub(server, "99.0.0", hub_image)
    status = client.get("/_hub/server/hub").json()
    assert status["latest"] == "99.0.0" and status["update_available"] is True
    started = client.post("/_hub/server/hub/update", headers=owner)
    assert started.status_code == 202
    assert job(server, started.json()["id"])["image"] == hub_image  # from the catalog, never the request
    assert client.get("/_hub/server/hub").json()["busy"] is True
    assert client.post("/_hub/server/hub/update", headers=owner).status_code == 409  # one at a time

    r, _docker, loads, _exits = make_runner(server)
    r.tick()
    assert job(server, started.json()["id"])["status"] == "done"
    assert "reverse_proxy studiohub-eeeeeeeeeeee:8090" in loads[-1]


def test_automatic_studiohub_updates(server: Settings, made: tuple[TestClient, dict[str, str]]) -> None:
    from studiohub import __version__

    client, owner = made
    hub_image = f"{REG}studiohub@sha256:{'f' * 64}"
    _offer_hub(server, "99.0.0", hub_image)
    conn = connect(server.database_path)
    assert runner.auto_update_hub(server, conn, __version__) is None  # off until the owner turns it on

    # Turning it on starts the update straight away when there's one.
    turned = client.put("/_hub/server/hub/updates", json={"updates": "auto"}, headers=owner).json()
    assert turned["updates"] == "auto" and turned["busy"] is True
    assert (
        client.put("/_hub/server/hub/updates", json={"updates": "sometimes"}, headers=owner).status_code
        == 422
    )
    # Housekeeping doesn't queue a second while one is waiting.
    assert runner.auto_update_hub(server, conn, __version__) is None

    # A version whose update failed isn't retried on its own.
    with transaction(conn):
        conn.execute("UPDATE installs SET status = 'failed' WHERE type = 'update_hub'")
    assert runner.auto_update_hub(server, conn, __version__) is None
    _offer_hub(server, "99.0.1", f"{REG}studiohub@sha256:{'a' * 64}")
    assert runner.auto_update_hub(server, conn, __version__) is not None  # a newer one is
    conn.close()

    # Hosted Studio Apps updates by its operator, never by itself.
    hosted = dataclasses.replace(server, hosted=True)
    conn = connect(server.database_path)
    assert runner.auto_update_hub(hosted, conn, __version__) is None
    conn.close()


def test_the_old_hub_stops_its_container_so_docker_doesnt_restart_it(
    server: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Docker restarts a hub whose process just ends ("unless-stopped"); one that's stopped stays
    stopped, so two hubs never run side by side after an update."""
    docker = FakeDocker()
    r = runner.Runner(server, docker, get=FakeApps(docker), write_site=lambda _: None)
    docker.create("0123456789ab", f"{REG}studiohub@sha256:{'0' * 64}", {}, [], "studioapps")
    docker.start("0123456789ab")
    monkeypatch.setenv("HOSTNAME", "0123456789ab")
    ended: list[int] = []
    monkeypatch.setattr(runner.os, "_exit", lambda code: ended.append(code))
    r.exit_process()
    assert "stop 0123456789ab" in docker.calls and not docker.containers["0123456789ab"].running
    assert ended == [0]
    # Outside a container (no such name), it simply ends.
    monkeypatch.setenv("HOSTNAME", "my-laptop")
    r.exit_process()
    assert ended == [0, 0] and docker.calls.count("stop 0123456789ab") == 1


def test_an_installed_app_the_catalog_dropped_can_still_be_removed(
    server: Settings, made: tuple[TestClient, dict[str, str]]
) -> None:
    """Timekeeper became Bookings: hubs with Timekeeper installed must still be able to remove it."""
    client, owner = made
    r, _, _, _ = make_runner(server)
    client.post("/_hub/server/installs", json={"type": "install_app", "slug": "echo"}, headers=owner)
    assert r.tick() is True
    Path(server.catalog).write_text("[]")
    listed = client.get("/_hub/server/catalog").json()["data"]
    assert [(e["slug"], e["installed"], e.get("retired")) for e in listed] == [("echo", True, True)]
    removing = client.post(
        "/_hub/server/installs", json={"type": "remove_app", "slug": "echo"}, headers=owner
    )
    assert removing.status_code == 202
    assert r.tick() is True
    assert job(server, removing.json()["id"])["status"] == "done"
    assert client.get("/_hub/server/catalog").json()["data"] == []
