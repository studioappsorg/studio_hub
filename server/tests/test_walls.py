"""Walls between apps: each runs as its own user, and can't read another's data (walls.py)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from studiohub import backups, jobs, runner, walls
from studiohub.config import Settings
from studiohub.db import connect, transaction
from tests.test_runner import BROKEN, V1, V2, FakeApps, app_row, job, made, make_runner, queue, server

__all__ = ["made", "server"]  # fixtures

Made = tuple[TestClient, dict[str, str]]
real = pytest.mark.skipif(not walls.on(), reason="only root can give files away")


class Files:
    """Stands in for being root: remembers who each folder was given to."""

    def __init__(self) -> None:
        self.given: dict[str, int] = {}
        self.order: list[tuple[str, int]] = []


@pytest.fixture
def files(monkeypatch: pytest.MonkeyPatch, server: Settings) -> Files:
    found = Files()

    def give(folder: Path, user: int) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        name = str(folder.relative_to(server.data_dir))
        found.given[name] = user
        found.order.append((name, user))

    monkeypatch.setattr(walls, "on", lambda: True)
    monkeypatch.setattr(walls, "_give", give)
    monkeypatch.setattr(walls, "_shared", lambda folder: folder.mkdir(parents=True, exist_ok=True))
    monkeypatch.setattr(walls, "_shut", lambda folder: None)
    return found


def legacy(settings: Settings, r: runner.Runner, monkeypatch: pytest.MonkeyPatch) -> str:
    """Echo as an earlier StudioHub installed it: everyone's user. Returns its container."""
    with monkeypatch.context() as before:
        before.setattr(walls, "on", lambda: False)
        queue(settings, "install_app", image=V1)
        r.tick()
    return app_row(settings)["container"]


def state(settings: Settings) -> dict[str, str]:
    conn = connect(settings.database_path)
    found = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM server_state")}
    conn.close()
    return found


def username(settings: Settings) -> str:
    conn = connect(settings.database_path)
    name: str = conn.execute("SELECT username FROM accounts").fetchone()[0]
    conn.close()
    return name


def test_a_new_app_gets_its_own_user(server: Settings, made: Made, files: Files) -> None:
    r, docker, _, _ = make_runner(server)
    queue(server, "install_app", image=V1)
    r.tick()
    container = docker.containers["echo-111111111111"]
    assert container.user == "10002:10002" and files.given["_apps/echo"] == 10002
    # Turned on for the account: its folder there is made for it.
    conn = connect(server.database_path)
    runner_ = jobs.JobRunner(server, lambda *_: (200, b"{}"))
    runner_._run(conn, conn.execute("SELECT * FROM jobs WHERE type = 'provision'").fetchone())
    assert files.given[f"{username(server)}/echo"] == 10002
    # Another app never gets the same one, even after the first is removed.
    with transaction(conn):
        assert walls.own_user(server, conn, "other") == 10003
        assert walls.own_user(server, conn, "echo") == 10002
    conn.close()
    # An update keeps its user, and starts beside the old one as before.
    docker.calls.clear()
    queue(server, "update_app", image=V2)
    r.tick()
    assert docker.containers["echo-222222222222"].user == "10002:10002"
    assert docker.calls.index("start echo-222222222222") < docker.calls.index("stop echo-111111111111")
    assert r.queue_walls() == []


def test_an_older_app_is_moved(
    server: Settings, made: Made, files: Files, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, docker, loads, _ = make_runner(server)
    old = legacy(server, r, monkeypatch)
    assert docker.containers[old].user == ""
    files.given.clear()
    who = username(server)
    (server.data_dir / who / "echo").mkdir(parents=True)
    assert r.queue_walls() == ["echo"] and r.queue_walls() == []
    docker.calls.clear()
    r.tick()
    new = app_row(server)["container"]
    assert new != old and set(docker.containers) == {new} and docker.containers[new].user == "10002:10002"
    assert files.given == {"_apps/echo": 10002, f"{who}/echo": 10002}
    # Never both at once: they can't share the files.
    assert docker.calls.index(f"stop {old}") < docker.calls.index(f"start {new}")
    assert f"reverse_proxy {new}:9009" in loads[-1]
    assert app_row(server)["image"] == V1 and state(server)["app_walled:echo"] == "1"
    assert not [k for k in state(server) if k.startswith(runner.MOVING)]
    assert r.queue_walls() == []


@pytest.mark.parametrize("how", ["unhealthy", "docker", "folders"])
def test_a_move_that_fails_is_undone(
    server: Settings, made: Made, files: Files, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    r, docker, loads, _ = make_runner(server)
    old = legacy(server, r, monkeypatch)
    routes = len(loads)
    r.queue_walls()
    if how == "unhealthy":
        r.get = lambda url: (500, b"")
        r.health_timeout = 0.1
    elif how == "docker":

        def refuse(*_: object, **__: object) -> None:
            raise RuntimeError("no room")

        monkeypatch.setattr(docker, "create", refuse)
    else:
        give = walls._give

        def once(folder: Path, user: int) -> None:
            give(folder, user)
            if user != server.app_uid:
                raise OSError("disk trouble")

        monkeypatch.setattr(walls, "_give", once)
    r.tick()
    conn = connect(server.database_path)
    last = conn.execute("SELECT id FROM installs ORDER BY created_at DESC, rowid DESC LIMIT 1").fetchone()[0]
    conn.close()
    assert job(server, last)["status"] == "failed" and "back as it was" in job(server, last)["log"]
    assert set(docker.containers) == {old} and docker.containers[old].running
    assert files.given["_apps/echo"] == server.app_uid and app_row(server)["container"] == old
    assert len(loads) == routes and "app_walled:echo" not in state(server)
    assert not [k for k in state(server) if k.startswith(runner.MOVING)]
    assert r.queue_walls() == []  # not over and over


def test_the_next_update_moves_it_if_the_first_try_failed(
    server: Settings, made: Made, files: Files, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, docker, _, _ = make_runner(server)
    old = legacy(server, r, monkeypatch)
    queue(server, "update_app", image=BROKEN)
    r.tick()
    assert set(docker.containers) == {old} and docker.containers[old].running
    queue(server, "update_app", image=V2)
    r.tick()
    assert docker.containers["echo-222222222222"].user == "10002:10002"
    assert app_row(server)["previous_image"] == V1


def test_the_hub_stopping_part_way_is_undone(
    server: Settings, made: Made, files: Files, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, docker, _, _ = make_runner(server)
    old = legacy(server, r, monkeypatch)
    r.queue_walls()

    def power_cut(*_: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(r, "_healthy", power_cut)
    with pytest.raises(KeyboardInterrupt):
        r.tick()
    assert not docker.containers[old].running and len(docker.containers) == 2
    again = runner.Runner(server, docker, get=FakeApps(docker), write_site=lambda _: None)
    again.recover()
    assert set(docker.containers) == {old} and docker.containers[old].running
    assert files.given["_apps/echo"] == server.app_uid
    conn = connect(server.database_path)
    assert conn.execute("SELECT COUNT(*) FROM installs WHERE status = 'running'").fetchone()[0] == 0
    conn.close()
    again.recover()  # nothing left to do


def test_not_a_server(server: Settings, made: Made, monkeypatch: pytest.MonkeyPatch) -> None:
    """Not root: apps run as their image says, as they always did."""
    monkeypatch.setattr(walls, "on", lambda: False)
    r, docker, _, _ = make_runner(server)
    queue(server, "install_app", image=V1)
    r.tick()
    assert docker.containers["echo-111111111111"].user == "" and r.queue_walls() == []
    r.recover()


def test_an_app_already_here_isnt_installed_again(server: Settings, made: Made, files: Files) -> None:
    r, docker, _, _ = make_runner(server)
    queue(server, "install_app", image=V1)
    r.tick()
    again = queue(server, "install_app", image=V2)
    r.tick()
    assert "already installed" in job(server, again)["log"] and set(docker.containers) == {
        "echo-111111111111"
    }


def test_backups_never_follow_links(server: Settings, made: Made) -> None:
    """An app can put a link in its folder, and the hub reads and writes as root."""
    client, _ = made
    del client
    conn = connect(server.database_path)
    account = conn.execute("SELECT * FROM accounts").fetchone()
    folder = server.data_dir / account["username"] / "echo"
    folder.mkdir(parents=True)
    (folder / "mine.txt").write_text("mine")
    secret = server.data_dir / "_hub" / "secret.txt"
    secret.write_text("the hub's")
    (folder / "stolen.txt").symlink_to(secret)
    (folder / "stolen").symlink_to(secret.parent)
    os.mkfifo(folder / "pipe")  # reading one would wait for ever
    saved = server.backup_dir / backups.backup(server, conn, account, "manual")["path"]
    assert sorted(str(p.relative_to(saved)) for p in saved.rglob("*")) == ["echo", "echo/mine.txt"]
    # A restore doesn't write through one, either.
    (folder / "mine.txt").unlink()
    (folder / "mine.txt").symlink_to(secret)
    backup_id = conn.execute("SELECT id FROM backups WHERE kind = 'manual'").fetchone()[0]
    backups.restore(server, conn, account, backup_id)
    conn.close()
    assert secret.read_text() == "the hub's"
    assert not (folder / "mine.txt").is_symlink() and (folder / "mine.txt").read_text() == "mine"


def as_user(user: int, code: str) -> str:
    done = subprocess.run(
        ["/usr/bin/python3", "-I", "-c", code],
        user=user,
        group=user,
        extra_groups=[],
        capture_output=True,
        text=True,
    )
    return done.stdout.strip() or done.stderr.strip().splitlines()[-1]


@real
def test_for_real(server: Settings, made: Made) -> None:
    """Real files and real users: each app reads and writes its own, and nothing else."""
    for above in (server.data_dir, *server.data_dir.parents):
        if above != Path("/tmp") and above.is_relative_to("/tmp"):
            above.chmod(0o755)
    conn = connect(server.database_path)
    who = username(server)
    with transaction(conn):
        one, two = (walls.own_user(server, conn, slug) for slug in ("one", "two"))
    for slug in ("one", "two"):  # as an earlier StudioHub left them
        for folder in (server.data_dir / who / slug / "sub", server.data_dir / "_apps" / slug):
            folder.mkdir(parents=True)
            (folder / "f.txt").write_text(slug)
    (server.data_dir / who / "one" / "link").symlink_to(server.data_dir / "_hub" / "hub.db")
    owner = (server.data_dir / "_hub" / "hub.db").stat().st_uid
    for slug, user in (("one", one), ("two", two)):
        walls.hand_over(server, conn, slug, user)
        with transaction(conn):
            walls.set_walled(conn, slug)
    conn.close()
    assert (server.data_dir / "_hub" / "hub.db").stat().st_uid == owner  # a link isn't followed
    mine, other = server.data_dir / who / "one", server.data_dir / who / "two"
    assert as_user(one, f"print(open({str(mine / 'sub/f.txt')!r}).read())") == "one"
    assert as_user(one, f"open({str(mine / 'new.txt')!r}, 'w').write('x'); print('ok')") == "ok"
    for path in (other / "sub/f.txt", server.data_dir / "_apps/two/f.txt"):
        assert "PermissionError" in as_user(one, f"print(open({str(path)!r}).read())")
    assert "PermissionError" in as_user(one, f"import os; print(os.listdir({str(other)!r}))")
    for path in (server.data_dir / "x", server.data_dir / who / "x", server.data_dir / "_apps/x"):
        assert "PermissionError" in as_user(one, f"import os; os.mkdir({str(path)!r})")
    # How Forms and Timekeeper find their accounts
    find = f"pathlib.Path({str(server.data_dir)!r}).glob('*/one/sub/f.txt')"
    assert as_user(one, f"import pathlib; print([p.read_text() for p in {find}])") == "['one']"
