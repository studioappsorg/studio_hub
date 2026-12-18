"""Apps with server ports and names of their own (Inbox): the catalog's `publish` and `hosts`."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from studiohub import __version__, business, runner
from studiohub.config import Settings
from studiohub.db import connect
from tests.test_runner import BROKEN, REG, V1, V2, job, made, make_runner, queue

PUBLISH = [[25, 2525], [465, 4465], [587, 5587], [993, 9993]]
OTHER = f"{REG}other@sha256:{'3' * 64}"
__all__ = ["made"]  # the fixture, with this file's server


@pytest.fixture
def server(settings: Settings, tmp_path: Path) -> Settings:
    catalog = tmp_path / "catalog.json"
    catalog.write_text(
        json.dumps(
            [
                {"slug": "echo", "name": "Echo", "image": V1, "port": 9009, "publish": PUBLISH,
                 "hosts": ["mail", "autoconfig", "autodiscover"]},
                {"slug": "other", "name": "Other", "image": OTHER, "publish": [[25, 2600]]},
            ]
        )
    )  # fmt: skip
    return dataclasses.replace(
        settings,
        registry=REG,
        catalog=str(catalog),
        base_url="https://studio.acme.example",
        caddy_site="studio.acme.example",
        hub_upstream="studiohub-app:8090",
        app_hub_url="http://studiohub-app:8090",
        host_data_dir="/opt/studioapps/studiohub/data",
        edge_sites_dir="/edge/sites",
        host_edge_sites="/opt/studioapps/edge/sites",
    )


def test_the_catalog_checks_ports_and_hosts(server: Settings) -> None:
    base = {"slug": "inbox", "name": "Inbox", "image": V1}
    assert runner.catalog_entry_problem(server, {**base, "publish": PUBLISH, "hosts": ["mail"]}) is None
    for publish, why in (
        ([[22, 2222]], "can't be published"),
        ([[80, 8080]], "can't be published"),
        ([[25, 25]], "above 1024"),
        ([[25, 2525], [25, 2526]], "twice"),
        ([[25]], "pairs"),
        ([[True, 2525]], "pairs"),
        ("25:2525", "isn't a list"),
    ):
        problem = runner.catalog_entry_problem(server, {**base, "publish": publish})
        assert problem and why in problem, publish
    assert "hosts may only be" in (runner.catalog_entry_problem(server, {**base, "hosts": ["www"]}) or "")
    # An entry for a newer hub is left out until this one catches up.
    later = runner.catalog_entry_problem(server, {**base, "min_hub": "99.0.0"})
    assert later and "needs StudioHub 99.0.0" in later
    assert runner.catalog_entry_problem(server, {**base, "min_hub": __version__}) is None


def test_mail_ports_are_published_and_updates_stop_the_old_one_first(
    server: Settings, made: tuple[TestClient, dict[str, str]]
) -> None:
    r, docker, loads, _ = make_runner(server)
    installed = queue(server, "install_app", image=V1)
    r.tick()
    assert job(server, installed)["status"] == "done", job(server, installed)["log"]
    container = docker.containers["echo-111111111111"]
    assert container.ports == [(25, 2525), (465, 4465), (587, 5587), (993, 9993)]

    # The mail host names go straight to the app, for its own paths only, without X-Studio-* headers.
    site = loads[-1]
    names = "mail.acme.example, autoconfig.acme.example, autodiscover.acme.example {"
    assert names in site
    block = site[site.index(names) :]
    assert "\trequest_header -X-Studio-*\n" in block and "forward_auth" not in block
    assert "@mail path /.well-known/* /mail/config-v1.1.xml /autodiscover/* /Autodiscover/* /dav/*" in block
    assert "reverse_proxy echo-111111111111:9009" in block and "respond 404" in block

    # Two containers can't hold the same ports: the old one stops before the new one starts.
    docker.calls.clear()
    update = queue(server, "update_app", image=V2)
    r.tick()
    assert job(server, update)["status"] == "done"
    assert docker.calls.index("stop echo-111111111111") < docker.calls.index("start echo-222222222222")
    assert set(docker.containers) == {"echo-222222222222"}
    assert docker.containers["echo-222222222222"].ports == container.ports

    # A broken version: the old one is started again.
    broken = queue(server, "update_app", image=BROKEN)
    r.tick()
    assert job(server, broken)["status"] == "failed"
    assert set(docker.containers) == {"echo-222222222222"} and docker.containers["echo-222222222222"].running

    # Another app wanting port 25 is refused before anything is downloaded.
    docker.calls.clear()
    clash = queue(server, "install_app", slug="other", image=OTHER)
    r.tick()
    refused = job(server, clash)
    assert refused["status"] == "failed" and "Echo already uses port 25" in refused["log"]
    assert not any(c.startswith(("pull", "create")) for c in docker.calls)


def test_host_names_need_a_named_hub(server: Settings, made: tuple[TestClient, dict[str, str]]) -> None:
    r, _, _, _ = make_runner(server)
    queue(server, "install_app", image=V1)
    r.tick()
    conn = connect(server.database_path)
    try:
        for unnamed in (
            dataclasses.replace(server, base_url="http://203.0.113.10", caddy_site="http://203.0.113.10"),
            dataclasses.replace(server, caddy_site=":80"),
        ):
            assert "autoconfig." not in runner.routes_config(unnamed, conn)
        # Two labels: the hub's own domain.
        short = dataclasses.replace(server, base_url="https://acme.example", caddy_site="acme.example")
        assert "\nmail.acme.example, autoconfig.acme.example" in runner.routes_config(short, conn)
        # Hosted: one mail server for every account, so only mail.<domain>.
        hosted = dataclasses.replace(
            server,
            hosted=True,
            base_url="https://getstudioapps.example",
            caddy_site="*.getstudioapps.example",
        )
        text = runner.routes_config(hosted, conn)
        assert "\nmail.getstudioapps.example {" in text and "autoconfig." not in text
    finally:
        conn.close()


def test_inbox_gets_the_sending_password() -> None:
    assert "inbox" in business.SENDING_SECRET_APPS and "inbox" not in business.BULK_APPS
