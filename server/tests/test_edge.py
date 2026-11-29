"""StudioHub's site file in the shared Caddy: written, checked by Caddy, and rolled back if refused."""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from studiohub.edge import Edge, EdgeRefused
from tests.test_gateway_live import CADDY, _free_port, _wait

GOOD = "http://hub.test {\n\trespond hub\n}\n"


class Caddy:
    """A stand-in for `caddy validate` / `caddy reload`: answers as told and records each call."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.refuse: str | None = None

    def __call__(self, command: str) -> tuple[int, str]:
        self.calls.append(command)
        if command == self.refuse:
            log = '{"level":"info","msg":"using config"}\n'
            return 1, log + "Error: adapting config: ambiguous site definition\n"
        return 0, ""


@pytest.fixture
def sites(tmp_path: Path) -> Path:
    folder = tmp_path / "sites"
    folder.mkdir()
    return folder


def test_a_good_file_is_written_checked_then_reloaded(sites: Path) -> None:
    caddy = Caddy()
    Edge(sites, caddy).write("studiohub", GOOD)
    assert (sites / "studiohub.caddy").read_text() == GOOD
    assert (sites / "studiohub.caddy").stat().st_mode & 0o777 == 0o644
    assert caddy.calls == ["validate", "reload"]
    assert (sites / ".lock").exists()  # the lock `studioapps` takes too
    Edge(sites, caddy).write("studiohub", GOOD)
    assert caddy.calls == ["validate", "reload"]  # unchanged: nothing to do


def test_a_refused_file_puts_the_old_one_back(sites: Path) -> None:
    caddy = Caddy()
    edge = Edge(sites, caddy)
    edge.write("studiohub", GOOD)
    caddy.refuse = "validate"
    with pytest.raises(EdgeRefused, match="ambiguous site definition"):
        edge.write("studiohub", "http://other.test {\n}\n")
    assert (sites / "studiohub.caddy").read_text() == GOOD
    assert not list(sites.glob("*.new"))


def test_a_refused_new_file_leaves_nothing_behind(sites: Path) -> None:
    caddy = Caddy()
    caddy.refuse = "reload"
    with pytest.raises(EdgeRefused, match=r"\(reload\)"):
        Edge(sites, caddy).write("studiohub", GOOD)
    assert not (sites / "studiohub.caddy").exists()
    assert caddy.calls == ["validate", "reload", "reload"]  # and Caddy is given the old config again


def test_names_and_the_folder_are_checked(sites: Path, tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        Edge(sites, Caddy()).write("../evil", GOOD)
    with pytest.raises(EdgeRefused, match="isn't there"):
        Edge(tmp_path / "missing", Caddy()).write("studiohub", GOOD)


@pytest.fixture
def real_edge(tmp_path: Path) -> Iterator[tuple[Edge, Path, int]]:
    """A real Caddy laid out the way studio-edge lays it out."""
    if not CADDY:
        pytest.skip("caddy not installed")
    port, admin = _free_port(), _free_port()
    (tmp_path / "sites").mkdir()
    (tmp_path / "snippets").mkdir()
    (tmp_path / "snippets" / "studio.caddy").write_text(
        f"(studio) {{\n\theader -Server\n\tlog {{\n\t\toutput file {tmp_path}/{{args[0]}}.log\n\t}}\n}}\n"
    )
    main = tmp_path / "Caddyfile"
    main.write_text(
        f"{{\n\tadmin 127.0.0.1:{admin}\n\thttp_port {port}\n}}\n"
        f"import {tmp_path}/snippets/*.caddy\nimport {tmp_path}/sites/*.caddy\n"
    )
    (tmp_path / "sites" / "other.caddy").write_text(f"http://other.test:{port} {{\n\trespond other\n}}\n")
    proc = subprocess.Popen([str(CADDY), "run", "--config", str(main), "--adapter", "caddyfile"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # fmt: skip

    def run(command: str) -> tuple[int, str]:
        args = [str(CADDY), command, "--config", str(main), "--adapter", "caddyfile"]
        if command == "reload":
            args += ["--address", f"127.0.0.1:{admin}"]
        done = subprocess.run(args, capture_output=True, text=True, timeout=30)
        return done.returncode, done.stdout + done.stderr

    try:
        _wait(f"http://127.0.0.1:{admin}/config/")
        yield Edge(tmp_path / "sites", run), tmp_path, port
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def test_real_caddy_takes_the_hubs_site_and_refuses_a_clash(real_edge: tuple[Edge, Path, int]) -> None:
    edge, folder, port = real_edge

    def answer(host: str) -> str:
        return httpx.get(f"http://127.0.0.1:{port}/", headers={"Host": host}).text

    edge.write("studiohub", f"http://hub.test:{port} {{\n\timport studio studiohub\n\trespond hub\n}}\n")
    assert answer("hub.test") == "hub" and answer("other.test") == "other"
    assert (folder / "studiohub.log").exists()  # the edge's shared settings applied
    with pytest.raises(EdgeRefused, match="ambiguous site definition"):
        edge.write("studiohub", f"http://other.test:{port} {{\n\trespond stolen\n}}\n")
    assert answer("hub.test") == "hub" and answer("other.test") == "other"
