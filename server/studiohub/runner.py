"""The runner: installs, updates and removes Studio apps on this server.

Owners ask for an install or update; the hub writes it to `installs`, and the runner carries
it out step by step, logging each step for the owner to read. It never runs arbitrary
commands: only these job types, only images from STUDIOHUB_REGISTRY pinned by digest (and
checked by STUDIOHUB_IMAGE_VERIFY_COMMAND, when set).

An update starts the new version beside the old one and checks its health before Caddy is
switched over; if it isn't healthy, the new container is removed and the old one carries on.
Routes live in StudioHub's site file in the server's shared Caddy (see edge.py), rewritten
from the hub's list of apps after every change, so the gateway always matches it.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import os
import secrets
import shlex
import sqlite3
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import __version__, apps, jobs, walls
from .config import Settings
from .db import connect, now, transaction
from .docker import Docker
from .edge import Edge, SiteWriter, docker_caddy
from .gateway import caddyfile
from .ids import new_id

log = logging.getLogger("studiohub")

HttpGet = Callable[[str], tuple[int, bytes]]


def http_get(url: str) -> tuple[int, bytes]:
    try:
        with urllib.request.urlopen(url, timeout=5) as response:  # an address the runner chose
            return int(response.status), response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except (OSError, ValueError):
        return 0, b""


def site_writer(settings: Settings, docker: Docker) -> SiteWriter | None:
    """Writes the hub's site file into the shared Caddy, when the hub runs behind one."""
    if not settings.edge_sites_dir:
        return None
    return Edge(Path(settings.edge_sites_dir), docker_caddy(docker, settings.edge_container)).writer()


class RefusedImage(ValueError):
    pass


def check_image(settings: Settings, image: str) -> None:
    """Only images from our registry, pinned to an exact digest, and verified when a check is set."""
    if not settings.registry or not image.startswith(settings.registry):
        raise RefusedImage(f"{image} isn't from the Studio Apps registry ({settings.registry or 'none set'})")
    _name, at, digest = image.partition("@")
    if not at or not digest.startswith("sha256:") or len(digest) != 71:
        raise RefusedImage(f"{image} must be pinned by digest (…@sha256:<64 hex>)")
    if settings.image_verify_command:
        command = settings.image_verify_command.replace("{image}", shlex.quote(image))
        result = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=300)
        if result.returncode != 0:
            raise RefusedImage(f"{image} failed verification: {(result.stderr or result.stdout)[-300:]}")


def _catalog_file(settings: Settings) -> list[dict[str, Any]]:
    if not settings.catalog or not os.path.isfile(settings.catalog):
        return []
    with open(settings.catalog, encoding="utf-8") as handle:
        entries: list[dict[str, Any]] = json.load(handle)
    return entries


def catalog(settings: Settings) -> list[dict[str, Any]]:
    """Apps the owner can install: from the STUDIOHUB_CATALOG file."""
    return [e for e in _catalog_file(settings) if e.get("kind") != "hub"]


# --------------------------------------------------------------------------- StudioHub's own updates

HUB_SLUG = "_hub"
"""The catalog lists the newest StudioHub as an entry with this slug and `"kind": "hub"`.
Hubs before 0.1.4 leave it out (a slug they reserve), so they never offer it as an app."""

HUB_UPDATES = ("notify", "auto")
"""How StudioHub updates itself: tell the owner there's a new version, or install it."""


def _version(value: str) -> tuple[int, ...]:
    parts = []
    for part in str(value).split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def newer(candidate: str, current: str) -> bool:
    """Whether version `candidate` comes after `current` (1.10.0 after 1.9.2)."""
    return bool(candidate) and _version(candidate) > _version(current)


def hub_release(settings: Settings) -> dict[str, Any] | None:
    """The newest StudioHub the catalog offers, or None."""
    return next((e for e in _catalog_file(settings) if e.get("kind") == "hub"), None)


def hub_updates(conn: sqlite3.Connection) -> str:
    value = _state(conn, "hub_updates", "notify")
    return value if value in HUB_UPDATES else "notify"


def set_hub_updates(conn: sqlite3.Connection, value: str) -> None:
    if value not in HUB_UPDATES:
        raise ValueError(f"Updates can be {' or '.join(HUB_UPDATES)}")
    _set_state(conn, "hub_updates", value)


def hub_update_busy(conn: sqlite3.Connection) -> bool:
    return bool(
        conn.execute(
            "SELECT 1 FROM installs WHERE type = 'update_hub' AND status IN ('pending', 'running')"
        ).fetchone()
    )


def hub_status(settings: Settings, conn: sqlite3.Connection, current: str) -> dict[str, Any]:
    """This StudioHub's version, the newest one offered, and how updates happen."""
    release = hub_release(settings)
    latest = str(release.get("version", "")) if release else ""
    return {
        "version": current,
        "latest": latest or None,
        "notes": str(release.get("notes", "")) if release else "",
        "update_available": newer(latest, current),
        "updates": hub_updates(conn),
        "busy": hub_update_busy(conn),
    }


def request_hub_update(
    settings: Settings, conn: sqlite3.Connection, current: str, by: str | None
) -> str | None:
    """Queue an update to the newest StudioHub in the catalog, when there's one and none is
    under way. The image always comes from the catalog. Returns the job's id, or None."""
    release = hub_release(settings)
    if not release or not newer(str(release.get("version", "")), current) or hub_update_busy(conn):
        return None
    return request(conn, "update_hub", HUB_SLUG, str(release["image"]), by)


def auto_update_hub(settings: Settings, conn: sqlite3.Connection, current: str) -> str | None:
    """With automatic updates on (and self-hosted), queue the newest StudioHub when there's one,
    inside the update window.
    A version whose update failed isn't tried again on its own; the owner can still ask."""
    from .updates import in_window

    if settings.hosted or hub_updates(conn) != "auto" or not in_window(conn):
        return None
    release = hub_release(settings)
    if not release:
        return None
    image = str(release["image"])
    tried = conn.execute(
        "SELECT 1 FROM installs WHERE type = 'update_hub' AND image = ? AND status = 'failed'", (image,)
    ).fetchone()
    if tried:
        return None
    with transaction(conn):
        return request_hub_update(settings, conn, current, None)


CATALOG_LIMIT = 1_000_000
"""The most a catalog may weigh, in bytes."""

FetchBytes = Callable[[str], bytes]


def fetch_bytes(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=20) as response:  # the operator's catalog address
        data: bytes = response.read(CATALOG_LIMIT + 1)
    if len(data) > CATALOG_LIMIT:
        raise ValueError("The catalog is too big")
    return data


def catalog_entry_problem(settings: Settings, entry: Any) -> str | None:
    """Why a catalog entry can't be offered, or None. Its image must pass the same checks as
    an install (our registry, pinned by digest), so a tampered catalog can't point anywhere else."""
    if not isinstance(entry, dict):
        return "not an object"
    slug, name, image = entry.get("slug"), entry.get("name"), entry.get("image")
    if entry.get("kind") == "hub":
        # The newest StudioHub: same image checks; no route, so no port or env.
        if slug != HUB_SLUG or not isinstance(image, str) or not isinstance(entry.get("version"), str):
            return "the StudioHub entry needs slug _hub, a version and an image"
        try:
            check_image(dataclasses.replace(settings, image_verify_command=""), image)
        except RefusedImage as exc:
            return f"StudioHub: {exc}"
        return None
    if not isinstance(slug, str) or not apps._SLUG.match(slug) or slug in apps.HUB_PATHS:
        return f"bad slug {slug!r}"
    if not isinstance(name, str) or not 1 <= len(name) <= 60:
        return f"{slug}: bad name"
    if not isinstance(image, str):
        return f"{slug}: no image"
    if not isinstance(entry.get("port", 8080), int) or not isinstance(entry.get("env", {}), dict):
        return f"{slug}: bad port or env"
    needs = entry.get("min_hub", "")
    if not isinstance(needs, str):
        return f"{slug}: bad min_hub"
    if newer(needs, __version__):
        return f"{slug}: needs StudioHub {needs} (this is {__version__})"
    problem = _publish_problem(entry.get("publish", [])) or _hosts_problem(entry.get("hosts", []))
    if problem:
        return f"{slug}: {problem}"
    try:
        check_image(dataclasses.replace(settings, image_verify_command=""), image)
    except RefusedImage as exc:
        return f"{slug}: {exc}"
    return None


PUBLISHABLE = frozenset({25, 465, 587, 993})
"""Server ports an app may have published (from the catalog's `publish`): the mail ports, for
Inbox. Nothing else, so a catalog can't take the web ports or SSH."""

HOST_NAMES = ("mail", "autoconfig", "autodiscover")
"""Names an app may have routed to it under the hub's mail domain (the catalog's `hosts`)."""


def _publish_problem(publish: Any) -> str | None:
    if not isinstance(publish, list):
        return "publish isn't a list"
    seen = set()
    for pair in publish:
        if (
            not isinstance(pair, list)
            or len(pair) != 2
            or not all(isinstance(p, int) and not isinstance(p, bool) for p in pair)
        ):
            return "publish needs [server port, container port] pairs"
        host, inside = pair
        if host not in PUBLISHABLE:
            return f"server port {host} can't be published (only {', '.join(map(str, sorted(PUBLISHABLE)))})"
        if not 1024 < inside < 65536:
            return f"container port {inside} must be above 1024"
        if host in seen:
            return f"server port {host} is listed twice"
        seen.add(host)
    return None


def _hosts_problem(hosts: Any) -> str | None:
    if not isinstance(hosts, list) or not all(h in HOST_NAMES for h in hosts):
        return f"hosts may only be {', '.join(HOST_NAMES)}"
    return None


def published(entry: dict[str, Any]) -> list[tuple[int, int]]:
    """The catalog entry's server ports, as (server, container) pairs."""
    return [(int(h), int(c)) for h, c in entry.get("publish", [])]


def mail_domain(settings: Settings) -> str:
    """The domain an app's mail host names go under: as Inbox works it out, from the address
    it's given. studio.acme.com → acme.com; hosted, {account}.getstudioapps.com →
    getstudioapps.com. Empty when the hub has no name (an IP or a port), as no certificate
    could be had for one."""
    host = settings.domain
    site = settings.caddy_site.split(",", 1)[0].strip()
    if not host or "." not in host or host.replace(".", "").isdigit() or site.startswith((":", "http://")):
        return ""
    if settings.hosted:
        return host
    parts = host.split(".")
    return ".".join(parts[1:]) if len(parts) > 2 else host


def host_routes(settings: Settings, rows: list[sqlite3.Row]) -> list[tuple[str, str]]:
    """(host names, upstream) for installed apps whose catalog entry has `hosts`. A hosted hub
    serves one mail server for everyone, so only mail.<domain>: each customer's own autoconfig
    names aren't the hub's to route."""
    base = mail_domain(settings)
    if not base:
        return []
    entries = {e.get("slug"): e for e in catalog(settings)}
    routes = []
    for row in rows:
        hosts = entries.get(row["slug"], {}).get("hosts", [])
        if settings.hosted:
            hosts = [h for h in hosts if h == "mail"]
        if hosts and row["upstream"]:
            routes.append((", ".join(f"{h}.{base}" for h in hosts), row["upstream"]))
    return routes


def catalog_is_stale(settings: Settings) -> bool:
    if not settings.catalog_url or not settings.catalog:
        return False
    try:
        age = time.time() - os.path.getmtime(settings.catalog)
    except OSError:
        return True
    return age >= settings.catalog_every_hours * 3600


def refresh_catalog(settings: Settings, fetch: FetchBytes = fetch_bytes) -> int:
    """Fetch the published catalog into the STUDIOHUB_CATALOG file. Entries that fail the
    checks are left out (and logged); if nothing usable arrives the old file is kept.
    Returns how many apps it now offers."""
    if not settings.catalog_url or not settings.catalog:
        raise RuntimeError("No catalog address is set (STUDIOHUB_CATALOG_URL)")
    if not settings.catalog_url.startswith("https://") and not settings.catalog_url.startswith("http://127."):
        raise RuntimeError("The catalog must come over https")
    entries = json.loads(fetch(settings.catalog_url))
    if not isinstance(entries, list):
        raise ValueError("The catalog isn't a list of apps")
    kept = []
    for entry in entries:
        problem = catalog_entry_problem(settings, entry)
        if problem:
            log.warning("Catalog entry left out: %s", problem)
        else:
            kept.append(entry)
    offered = [e for e in kept if e.get("kind") != "hub"]
    if entries and not offered:
        raise ValueError("No app in the catalog passed the checks, so the old one was kept")
    target = Path(settings.catalog)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(kept, indent=2), encoding="utf-8")
    temporary.replace(target)
    return len(offered)


def _state(conn: sqlite3.Connection, key: str, default: str) -> str:
    row = conn.execute("SELECT value FROM server_state WHERE key = ?", (key,)).fetchone()
    return str(row["value"]) if row else default


def _set_state(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO server_state (key, value) VALUES (?, ?)"
        " ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def _clear_state(conn: sqlite3.Connection, key: str) -> None:
    conn.execute("DELETE FROM server_state WHERE key = ?", (key,))


MOVING = "app_moving:"
"""server_state, while an app is being given its own user: which containers, to undo it if we stop."""


def routes_config(settings: Settings, conn: sqlite3.Connection) -> str:
    """The hub's site file for the shared Caddy, from the hub's list of apps."""
    rows = conn.execute("SELECT * FROM apps WHERE status = 'installed' ORDER BY slug").fetchall()
    extra = ""
    if settings.caddy_extra and os.path.isfile(settings.caddy_extra):
        with open(settings.caddy_extra, encoding="utf-8") as handle:
            extra = handle.read()
    from . import addresses
    from .domain import moved_from

    site = settings.caddy_site
    # Once the hub has a name, its old address (the server's IP) sends people on to it.
    named = not settings.hosted and not site.startswith((":", "http://")) and settings.public_ip
    return caddyfile(
        rows,
        site=site,
        hub=_state(conn, "hub_upstream", settings.hub_upstream),
        extra=extra,
        snippet="studiohub",
        redirect_from=f"http://{settings.public_ip}" if named else "",
        moved_from=() if settings.hosted else moved_from(conn, site),
        hosts=host_routes(settings, rows),
        addresses=addresses.routes(conn),
    )


def request(
    conn: sqlite3.Connection,
    kind: str,
    slug: str = "",
    image: str = "",
    by: str | None = None,
    *,
    base_url: str = "",
) -> str:
    install_id = new_id("install")
    conn.execute(
        "INSERT INTO installs (id, type, slug, image, requested_by, created_at, base_url)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (install_id, kind, slug, image, by, now(), base_url),
    )
    return install_id


class Runner:
    def __init__(
        self,
        settings: Settings,
        docker: Docker,
        *,
        get: HttpGet = http_get,
        write_site: SiteWriter | None = None,
        upstream_for: Callable[[str, int], str] | None = None,
        exit_process: Callable[[], None] | None = None,
        health_timeout: float = 60.0,
        poll: float = 1.0,
        walls_after: float = 120.0,
    ) -> None:
        self.settings = settings
        self.docker = docker
        self.get = get
        self.write_site = write_site or site_writer(settings, docker)
        self.upstream_for = upstream_for or (lambda container, port: f"http://{container}:{port}")
        self.exit_process = exit_process or self._stop_self
        self.health_timeout = health_timeout
        self.poll = poll
        self.walls_after = walls_after
        self._log: list[str] = []

    def _stop_self(self) -> None:
        """Stop this StudioHub once the new one has taken over. Its container is stopped through
        Docker, not just left: Docker restarts a container whose process ends (the hub's restart
        policy is "unless-stopped"), but leaves one that was stopped. Inside a container its name
        is the hostname. Ending the process is the fallback."""
        me = os.environ.get("HOSTNAME", "")
        try:
            if me and self.docker.exists(me):
                self.docker.stop(me)  # Docker ends this process as part of stopping it
        except Exception:
            log.exception("Couldn't stop this StudioHub's container; ending the process instead")
        os._exit(0)

    # ------------------------------------------------------------------ helpers

    def say(self, line: str) -> None:
        self._log.append(f"{now()[11:19]} {line}")
        log.info("Runner: %s", line)

    def _healthy(self, upstream: str, path: str = "/_studio/health") -> bool:
        deadline = time.monotonic() + self.health_timeout
        while time.monotonic() < deadline:
            status, _ = self.get(upstream + path)
            if status == 200:
                return True
            time.sleep(self.poll)
        return False

    def _container_name(self, slug: str, image: str) -> str:
        return f"{slug}-{image.rpartition('@sha256:')[2][:12]}"

    def _app_env(self, slug: str, credential: str, entry: dict[str, Any]) -> dict[str, str]:
        # Where people reach the app: one address self-hosted; each account's own when hosted,
        # where the app fills in {account} itself (MAILSTUDIO_BASE_URL=https://{account}.…/mail).
        parts = urlsplit(self.settings.base_url)
        port = f":{parts.port}" if parts.port else ""
        public = (
            f"{parts.scheme}://{{account}}.{self.settings.domain}{port}"
            if self.settings.hosted
            else self.settings.base_url
        )
        env = {
            "STUDIO_HUB": "on",
            "STUDIO_BASE_PATH": f"/{slug}",
            "STUDIO_HUB_URL": self.settings.app_hub_url or f"http://{self.settings.hub_upstream}",
            "STUDIO_APP_CREDENTIAL": credential,
            "STUDIO_GATEWAY_IPS": self.settings.gateway_ip,
        }
        for key, value in dict(entry.get("env", {})).items():
            env[str(key)] = str(value).replace("{public_url}", public).replace("{slug}", slug)
        return env

    def reload_routes(self, conn: sqlite3.Connection) -> None:
        if self.write_site is None:
            self.say("No shared Caddy here (no STUDIOHUB_EDGE_SITES): routes left as they are")
            return
        self.write_site(routes_config(self.settings, conn))
        count = conn.execute("SELECT COUNT(*) FROM apps WHERE status = 'installed'").fetchone()[0]
        self.say(f"Gateway routes reloaded ({count} app{'s' if count != 1 else ''})")

    # ------------------------------------------------------------------ jobs

    def _entry(self, slug: str) -> dict[str, Any]:
        for entry in catalog(self.settings):
            if entry.get("slug") == slug:
                return entry
        return {"slug": slug, "port": 8080}

    def _create_app(
        self, conn: sqlite3.Connection, slug: str, container: str, image: str, credential: str, user: int
    ) -> None:
        host_data = self.settings.host_data_dir or str(self.settings.data_dir)
        self.docker.create(
            container,
            image,
            self._app_env(slug, credential, self._entry(slug)),
            [f"{host_data}:/data"],
            self.settings.docker_network,
            # Not walled (or not on a server): whichever user the image says.
            user=f"{user}:{user}" if user else "",
            ports=published(self._entry(slug)),
        )

    def _check_ports_free(self, conn: sqlite3.Connection, slug: str) -> None:
        """One app per server port: refuse before anything is downloaded or started."""
        wanted = {h for h, _ in published(self._entry(slug))}
        if not wanted:
            return
        for row in conn.execute(
            "SELECT slug, name FROM apps WHERE status = 'installed' AND slug != ?", (slug,)
        ).fetchall():
            taken = wanted & {h for h, _ in published(self._entry(row["slug"]))}
            if taken:
                ports = ", ".join(map(str, sorted(taken)))
                raise RuntimeError(f"{row['name']} already uses port {ports} on this server")

    def install_app(self, conn: sqlite3.Connection, slug: str, image: str) -> None:
        check_image(self.settings, image)
        self.say(f"Image accepted: {image}")
        running = conn.execute(
            "SELECT container FROM apps WHERE slug = ? AND status = 'installed'", (slug,)
        ).fetchone()
        if running and running["container"] and self.docker.exists(running["container"]):
            raise RuntimeError(f"{slug} is already installed here")
        port = int(self._entry(slug).get("port", 8080))
        self._check_ports_free(conn, slug)
        container = self._container_name(slug, image)
        credential = "shc_" + secrets.token_urlsafe(32)
        self.docker.pull(image)
        self.say("Image downloaded")
        user = 0
        if walls.on():
            with transaction(conn):
                user = walls.own_user(self.settings, conn, slug)
            walls.hand_over(self.settings, conn, slug, user)  # anything kept from last time
        else:
            walls.app_folder(self.settings, conn, slug)
        self._create_app(conn, slug, container, image, credential, user)
        self.docker.start(container)
        upstream = self.upstream_for(container, port)
        self.say(f"Started {container}; waiting for it to be healthy")
        if not self._healthy(upstream):
            self.docker.stop(container)
            self.docker.remove(container)
            raise RuntimeError(f"{container} didn't become healthy, so it was removed")
        status, body = self.get(upstream + "/_studio/manifest")
        if status != 200:
            raise RuntimeError(f"{container} has no manifest ({status})")
        manifest = apps.Manifest.model_validate_json(body)
        if manifest.slug != slug:
            raise RuntimeError(f"The image is {manifest.slug!r}, not {slug!r}")
        with transaction(conn):
            app_id = apps.register(conn, manifest, upstream)
            apps.new_credential(conn, app_id, credential)
            if user:
                walls.set_walled(conn, slug)
            conn.execute(
                "UPDATE apps SET image = ?, container = ?, status = 'installed' WHERE id = ?",
                (image, container, app_id),
            )
            installed = conn.execute("SELECT * FROM apps WHERE id = ?", (app_id,)).fetchone()
            role = "owner" if "owner" in manifest.role_ids() else manifest.default_role
            for account in conn.execute("SELECT id FROM accounts WHERE status = 'active'").fetchall():
                apps.enable(conn, account["id"], app_id)
                # Whoever owns the account can open it straight away, as after a hosted signup.
                for owner in conn.execute(
                    "SELECT u.id FROM users u JOIN account_roles r ON r.user_id = u.id"
                    " WHERE u.account_id = ? AND r.role = 'owner' AND u.status = 'active'",
                    (account["id"],),
                ).fetchall():
                    if apps.grants_for_user(conn, owner["id"]).get(slug) is None:
                        apps.set_grant(conn, owner["id"], installed, role)
                        jobs.user_changed(conn, owner["id"], account["id"], [app_id])
        self.say(f"{manifest.name} {manifest.version} installed and turned on")
        self.reload_routes(conn)

    def update_app(self, conn: sqlite3.Connection, slug: str, image: str, *, recreate: bool = False) -> None:
        """Start `image` beside the running container and switch once it's healthy. With
        `recreate`, the same image is started again, to pick up a new address."""
        app = conn.execute("SELECT * FROM apps WHERE slug = ?", (slug,)).fetchone()
        if app is None or not app["container"]:
            raise RuntimeError(f"{slug} isn't installed by the runner, so it can't be updated here")
        moving = walls.on() and not walls.walled(conn, slug)
        same = app["image"] == image
        if same and not recreate and not moving:
            self.say("Already running that version")
            return
        check_image(self.settings, image)
        self.say(f"Image accepted: {image}")
        port = int(self._entry(slug).get("port", 8080))
        ports = published(self._entry(slug))
        new = self._container_name(slug, image)
        old = app["container"]
        if new == old or same:  # the same image again: the new container needs a name of its own
            new = f"{new}-{secrets.token_hex(2)}"
        credential = "shc_" + secrets.token_urlsafe(32)
        self.docker.pull(image)
        self.say("Image downloaded")
        if self.docker.exists(new):
            self.docker.remove(new)
        user = 0
        if walls.on():
            with transaction(conn):
                user = walls.own_user(self.settings, conn, slug)
                if moving:
                    _set_state(conn, f"{MOVING}{slug}", json.dumps({"old": old, "new": new}))
        try:
            if moving:
                # The two can't share the files, as they do below, so there's a short gap.
                self.say(f"Giving {app['name']} a user of its own, so no other app can read its data")
                self.docker.stop(old)
                walls.hand_over(self.settings, conn, slug, user)
            else:
                walls.app_folder(self.settings, conn, slug)
                if ports:
                    # Two containers can't hold the same server ports: a few seconds without
                    # them (mail servers sending to it try again).
                    self.say(f"Stopping {old} first, as it holds server ports the new one needs")
                    self.docker.stop(old)
            self._create_app(conn, slug, new, image, credential, user)
            self.docker.start(new)
            upstream = self.upstream_for(new, port)
            beside = "" if moving or ports else f" beside {old}"
            self.say(f"Started {new}{beside}; checking it's healthy")
            if not self._healthy(upstream):
                self.say(f"{new} wasn't healthy: removed it; {old} carries on as before")
                raise RuntimeError("The new version didn't start properly, so the old one was kept")
            status, body = self.get(upstream + "/_studio/manifest")
            manifest = apps.Manifest.model_validate_json(body) if status == 200 else apps.manifest_of(app)
            with transaction(conn):
                apps.register(conn, manifest, upstream)
                apps.new_credential(conn, app["id"], credential)
                conn.execute(
                    "UPDATE apps SET image = ?, previous_image = ?, container = ? WHERE id = ?",
                    (image, app["previous_image"] if same else app["image"], new, app["id"]),
                )
                if moving:
                    walls.set_walled(conn, slug)
                    _clear_state(conn, f"{MOVING}{slug}")
        except Exception:
            if moving:
                self._move_back(conn, slug, old, new)
            else:
                self.docker.stop(new)
                self.docker.remove(new)
                if ports:
                    self.docker.start(old)
            raise
        self._switch_routes(conn, patient=moving)
        self.docker.stop(old)
        self.docker.remove(old)
        self.say(f"Switched to {manifest.name} {manifest.version}; removed {old}")

    def _switch_routes(self, conn: sqlite3.Connection, patient: bool) -> None:
        """`patient`: the old container has already stopped, so try again rather than leave it there."""
        for left in (2, 1, 0):
            try:
                return self.reload_routes(conn)
            except Exception as exc:
                if not patient or not left:
                    raise
                self.say(f"Couldn't switch the gateway yet ({exc}); trying again")
                time.sleep(self.poll * 2)

    def _move_back(self, conn: sqlite3.Connection, slug: str, old: str, new: str) -> None:
        """Giving an app its own user didn't work out: everything as it was."""
        self.docker.stop(new)
        self.docker.remove(new)
        walls.hand_over(self.settings, conn, slug, self.settings.app_uid)
        self.docker.start(old)
        with transaction(conn):
            _clear_state(conn, f"{MOVING}{slug}")
        self.say(f"Put {slug} back as it was")

    def recover(self) -> None:
        """When the hub starts: if it was stopped while moving an app, that app is off. Put it back."""
        if not walls.on():
            return
        conn = connect(self.settings.database_path)
        try:
            for row in conn.execute(
                "SELECT key, value FROM server_state WHERE key LIKE ?", (f"{MOVING}%",)
            ).fetchall():
                slug, names = row["key"].removeprefix(MOVING), json.loads(row["value"])
                self._log = []
                self._move_back(conn, slug, names["old"], names["new"])
                with transaction(conn):
                    conn.execute(
                        "UPDATE installs SET status = 'failed', log = ?, finished_at = ?"
                        " WHERE slug = ? AND status = 'running'",
                        ("StudioHub was stopped part-way.\n" + "\n".join(self._log), now(), slug),
                    )
            walls.mend(self.settings, conn)
        finally:
            conn.close()

    def queue_walls(self) -> list[str]:
        """Move apps from before 0.9.5 to a user each (walls.py): the same version again, once each.
        One that fails carries on as it was, and is moved with its next update instead."""
        if not walls.on():
            return []
        conn = connect(self.settings.database_path)
        queued = []
        try:
            with transaction(conn):
                for app in conn.execute(
                    "SELECT slug, image FROM apps WHERE status = 'installed' AND container != ''"
                    " AND image != '' ORDER BY slug"
                ).fetchall():
                    tried = f"app_wall_tried:{app['slug']}"
                    busy = conn.execute(
                        "SELECT 1 FROM installs WHERE slug = ? AND status IN ('pending', 'running')",
                        (app["slug"],),
                    ).fetchone()
                    if busy or walls.walled(conn, app["slug"]) or _state(conn, tried, ""):
                        continue
                    _set_state(conn, tried, app["image"])
                    request(conn, "update_app", app["slug"], app["image"], None)
                    queued.append(app["slug"])
        finally:
            conn.close()
        return queued

    def reconfigure_app(self, conn: sqlite3.Connection, slug: str, base_url: str) -> None:
        """Recreate an app's container with the hub's new address (after a domain change)."""
        app = conn.execute("SELECT * FROM apps WHERE slug = ?", (slug,)).fetchone()
        if app is None or app["status"] != "installed" or not app["container"]:
            self.say(f"{slug} isn't running here any more; nothing to move")
            return
        if base_url != self.settings.base_url:
            raise RuntimeError(f"StudioHub is at {self.settings.base_url}, not {base_url}")
        self.say(f"Moving {app['name']} to {base_url}")
        self.update_app(conn, slug, app["image"], recreate=True)

    def remove_app(self, conn: sqlite3.Connection, slug: str) -> None:
        app = conn.execute("SELECT * FROM apps WHERE slug = ?", (slug,)).fetchone()
        if app is None:
            raise RuntimeError(f"No app {slug!r}")
        with transaction(conn):
            conn.execute("UPDATE apps SET status = 'disabled' WHERE id = ?", (app["id"],))
            for account_id in [r["account_id"] for r in conn.execute(
                "SELECT account_id FROM account_apps WHERE app_id = ?", (app["id"],)
            )]:  # fmt: skip
                jobs.enqueue(conn, "deprovision", app["id"], account_id)
        self.reload_routes(conn)
        if app["container"]:
            self.docker.stop(app["container"])
            self.docker.remove(app["container"])
        self.say(f"{app['name']} removed. Its data is kept, in case it's installed again")

    def update_hub(self, conn: sqlite3.Connection, image: str) -> None:
        """Start the new hub beside this one, switch Caddy to it once it's healthy, then stop."""
        check_image(self.settings, image)
        self.docker.pull(image)
        new = self._container_name("studiohub", image)
        if self.docker.exists(new):
            self.docker.remove(new)
        env = {k: v for k, v in os.environ.items() if k.startswith("STUDIOHUB_")}
        env["STUDIOHUB_HUB_UPSTREAM"] = f"{new}:8090"
        host_data = self.settings.host_data_dir or str(self.settings.data_dir)
        binds = [f"{host_data}:/data", f"{self.settings.docker_socket}:/var/run/docker.sock"]
        if self.settings.edge_sites_dir and self.settings.host_edge_sites:
            binds.append(f"{self.settings.host_edge_sites}:{self.settings.edge_sites_dir}")
        # Apps reach the hub by this name, so it carries over to the new one.
        self.docker.create(new, image, env, binds, self.settings.docker_network, aliases=["studiohub-app"])
        self.docker.start(new)
        upstream = self.upstream_for(new, 8090)
        self.say(f"Started {new}; checking it's healthy")
        if not self._healthy(upstream, "/_hub/health"):
            self.docker.stop(new)
            self.docker.remove(new)
            raise RuntimeError("The new StudioHub didn't start properly, so this one carries on")
        with transaction(conn):
            _set_state(conn, "hub_upstream", upstream.split("://", 1)[1])
            _set_state(conn, "previous_hub_image", _state(conn, "hub_image", ""))
            _set_state(conn, "hub_image", image)
        self.reload_routes(conn)
        self.say("Switched the gateway to the new StudioHub; this one is stopping")

    # ------------------------------------------------------------------ running

    def tick(self) -> bool:
        """Run the oldest waiting job. Returns whether there was one."""
        conn = connect(self.settings.database_path)
        try:
            with transaction(conn):
                # A move to a new address waits until this hub runs at it (it restarts to).
                job = conn.execute(
                    "SELECT * FROM installs WHERE status = 'pending'"
                    " AND NOT (type = 'reconfigure_app' AND base_url != ?)"
                    " ORDER BY created_at LIMIT 1",
                    (self.settings.base_url,),
                ).fetchone()
                if job is None:
                    return False
                conn.execute("UPDATE installs SET status = 'running' WHERE id = ?", (job["id"],))
            self._log = []
            stopping = False
            try:
                kind = job["type"]
                if kind == "install_app":
                    self.install_app(conn, job["slug"], job["image"])
                elif kind == "update_app":
                    self.update_app(conn, job["slug"], job["image"])
                elif kind == "remove_app":
                    self.remove_app(conn, job["slug"])
                elif kind == "update_hub":
                    self.update_hub(conn, job["image"])
                    stopping = True
                elif kind == "reload_routes":
                    self.reload_routes(conn)
                elif kind == "reconfigure_app":
                    self.reconfigure_app(conn, job["slug"], job["base_url"])
                status = "done"
            except Exception as exc:
                self.say(f"Stopped: {exc}")
                status = "failed"
            with transaction(conn):
                conn.execute(
                    "UPDATE installs SET status = ?, log = ?, finished_at = ? WHERE id = ?",
                    (status, "\n".join(self._log), now(), job["id"]),
                )
            if stopping and status == "done":
                threading.Timer(2.0, self.exit_process).start()
            return True
        finally:
            conn.close()

    def run(self, stop: threading.Event, idle_seconds: float = 2.0) -> None:
        # Apps aren't moved until this hub has been up a while. A new hub starts beside the one
        # it replaces, and may yet be found unhealthy and removed.
        walls_at = time.monotonic() + self.walls_after
        try:
            self.recover()
        except Exception:
            log.exception("Couldn't put an app back as it was")
        while not stop.is_set():
            try:
                busy = self.tick()
                if not busy and time.monotonic() >= walls_at:
                    walls_at = time.monotonic() + self.walls_after
                    busy = bool(self.queue_walls())
            except Exception:
                log.exception("Runner tick failed")
                busy = False
            if not busy:
                stop.wait(idle_seconds)
