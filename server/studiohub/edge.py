"""StudioHub's site file in the server's shared Caddy (the Studio Apps "edge").

Every Studio app on a server sits behind one Caddy, set up by the `studioapps` command
(studio-edge's edge.sh) in /opt/studioapps/edge. Each app owns one file in its `sites/`
folder. StudioHub's is `studiohub.caddy`: its own address, and every app path it routes
through its sign-in check. StudioHub rewrites that file whenever its apps change.

A change is made exactly the way `studioapps site add` makes one, under the same lock:
write the file, check Caddy's whole configuration, then reload. If Caddy refuses either
step, the previous file is put back, so the other apps on the server never notice.
"""

from __future__ import annotations

import contextlib
import os
import re
from collections.abc import Callable, Iterator
from pathlib import Path

from .docker import Docker

SITE_NAME = "studiohub"
CADDYFILE = "/etc/caddy/Caddyfile"
_NAME = re.compile(r"^[a-z][a-z0-9-]{1,40}$")

RunCaddy = Callable[[str], tuple[int, str]]
"""Runs `caddy validate` or `caddy reload` against the edge's configuration: (exit code, output)."""

SiteWriter = Callable[[str], None]
"""Puts StudioHub's site file live, or raises EdgeRefused and leaves the old one in place."""


class EdgeRefused(RuntimeError):
    """Caddy refused the new configuration. The previous one is still live."""


def docker_caddy(docker: Docker, container: str) -> RunCaddy:
    """Runs Caddy's commands inside the edge's container, where its admin API listens."""

    def run(command: str) -> tuple[int, str]:
        return docker.exec(container, ["caddy", command, "--config", CADDYFILE, "--adapter", "caddyfile"])

    return run


def _complaint(output: str) -> str:
    """Caddy logs JSON lines, then says what's wrong in plain text."""
    lines = [line for line in output.splitlines() if line.strip() and not line.startswith("{")]
    return "\n".join(lines[-3:]) or output.strip()[-300:] or "no reason given"


@contextlib.contextmanager
def _locked(sites: Path) -> Iterator[None]:
    """The lock `studioapps` takes too, so the hub and an installer never change things at once."""
    import fcntl  # POSIX only; the edge only exists on Linux servers

    with open(sites / ".lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


class Edge:
    def __init__(self, sites: Path, run_caddy: RunCaddy) -> None:
        self.sites = sites
        self.run_caddy = run_caddy

    def _check_and_reload(self) -> None:
        for command in ("validate", "reload"):
            code, output = self.run_caddy(command)
            if code != 0:
                raise EdgeRefused(f"Caddy refused the new configuration ({command}): {_complaint(output)}")

    def write(self, name: str, text: str) -> None:
        if not _NAME.match(name):
            raise ValueError(f"{name!r} isn't a site name")
        if not self.sites.is_dir():
            raise EdgeRefused(f"The shared Caddy's sites folder ({self.sites}) isn't there")
        target = self.sites / f"{name}.caddy"
        with _locked(self.sites):
            previous = target.read_text(encoding="utf-8") if target.exists() else None
            if previous == text:
                return
            fresh = target.with_name(target.name + ".new")
            fresh.write_text(text, encoding="utf-8")
            os.chmod(fresh, 0o644)
            fresh.replace(target)
            try:
                self._check_and_reload()
            except EdgeRefused:
                if previous is None:
                    target.unlink(missing_ok=True)
                else:
                    target.write_text(previous, encoding="utf-8")
                # A failed reload may have left Caddy unsure; give it the old configuration again.
                self.run_caddy("reload")
                raise

    def writer(self, name: str = SITE_NAME) -> SiteWriter:
        return lambda text: self.write(name, text)
