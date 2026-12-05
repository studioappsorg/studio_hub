"""Runtime configuration.

Every setting has a working default, so `studiohub serve` needs no environment
variables on a developer's machine. Override with STUDIOHUB_* variables.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

_REPO_WEB = Path(__file__).resolve().parents[2] / "web" / "dist"


@dataclass(frozen=True, slots=True)
class Settings:
    data_dir: Path
    """The shared data folder: `_hub/` for StudioHub itself, then one folder per account."""

    base_url: str = "http://localhost:8090"
    """Public address of the hub, used in links in emails."""

    web_dir: Path = field(default=_REPO_WEB)
    """The built web app (`web/dist`); the Docker image copies it to /app/web."""

    hosted: bool = False
    """Hosted mode (STUDIOHUB_HOSTED=1): many accounts, each at `<username>.<domain>`, where the
    domain comes from `base_url`; the bare domain shows the public signup page."""

    signup_host: str = ""
    """Where hosted signup lives (STUDIOHUB_SIGNUP_HOST), e.g. start.getstudioapps.com, so the
    bare domain can stay the WordPress site. Empty: the bare domain itself."""

    support_email: str = ""
    """Studio Apps support's address (STUDIOHUB_SUPPORT_EMAIL). Owners can let support in as an
    admin from Account > People, and take that access away again."""

    status_token: str = ""
    """Bearer token for /_hub/status, for uptime monitoring (STUDIOHUB_STATUS_TOKEN)."""

    key_max_age_days: int = 90
    """Signing keys are replaced this often; the previous one stays published a while longer."""

    signup_apps: str = "all"
    """Apps a new hosted account starts with: "all", "none" or slugs like "mail,ledger"."""

    backup_every_hours: int = 24
    """How often each account's data is backed up (STUDIOHUB_BACKUP_EVERY_HOURS; 0 turns it off)."""

    backup_keep: int = 14
    """How many scheduled backups to keep per account (STUDIOHUB_BACKUP_KEEP)."""

    backup_command: str = ""
    """Run after each backup with the backup's folder as its argument, to copy it off the
    server, e.g. "rclone copy {path} remote:studio-backups/{account}" (STUDIOHUB_BACKUP_COMMAND)."""

    delete_grace_days: int = 14
    """How long a deleted account can still be brought back (STUDIOHUB_DELETE_GRACE_DAYS)."""

    registry: str = ""
    """Where app images may come from, e.g. "ghcr.io/studioappsorg/" (STUDIOHUB_REGISTRY).
    Empty: the runner refuses every image."""

    image_verify_command: str = ""
    """Run before an image is used, e.g. "cosign verify --key /etc/studio/cosign.pub {image}";
    the image is refused unless it succeeds (STUDIOHUB_IMAGE_VERIFY_COMMAND)."""

    docker_socket: str = "/var/run/docker.sock"
    docker_network: str = "studioapps"
    """The Docker network the shared Caddy, the hub and every app share (STUDIOHUB_DOCKER_NETWORK).
    The shared Caddy (studio-edge) creates it."""

    host_data_dir: str = ""
    """The data folder's path on the server itself, for mounting into app containers
    (STUDIOHUB_HOST_DATA_DIR). Empty: the same as data_dir."""

    app_uid: int = 10001
    """The user every Studio app runs as in its container (STUDIOHUB_APP_UID). Account folders
    belong to it, so apps can create their own folder inside: /data/<account>/<app>/."""

    edge_sites_dir: str = ""
    """The shared Caddy's `sites/` folder as the hub sees it, e.g. /edge/sites, where the hub
    keeps its own `studiohub.caddy` (STUDIOHUB_EDGE_SITES). Empty: routes aren't managed."""

    host_edge_sites: str = ""
    """That folder's path on the server, e.g. /opt/studioapps/edge/sites, for mounting into a
    new hub when it updates itself (STUDIOHUB_HOST_EDGE_SITES)."""

    edge_container: str = "studioapps-edge"
    """The shared Caddy's container, where `caddy validate` and `caddy reload` run
    (STUDIOHUB_EDGE_CONTAINER)."""

    caddy_site: str = ":80"
    """The hub's address in its site file (STUDIOHUB_CADDY_SITE): `http://<server IP>` until
    the setup wizard sets a domain, then the domain (Caddy gets its certificate itself)."""

    hub_upstream: str = "127.0.0.1:8090"
    """Where Caddy reaches the hub (STUDIOHUB_HUB_UPSTREAM)."""

    app_hub_url: str = ""
    """Where apps reach the hub's API and keys (STUDIOHUB_APP_HUB_URL), on the network they
    share with it. Empty: http://<hub_upstream>."""

    caddy_extra: str = ""
    """A file whose lines go inside the hub's site block, e.g. a `tls { dns … }` block
    for a wildcard certificate (STUDIOHUB_CADDY_EXTRA)."""

    gateway_ip: str = "172.31.250.2"
    """The shared Caddy's address on the Docker network, which apps trust X-Studio-* headers
    from (STUDIOHUB_GATEWAY_IP). Fixed by studio-edge."""

    catalog: str = ""
    """A JSON file listing installable apps: [{slug, name, image, description}] (STUDIOHUB_CATALOG)."""

    catalog_url: str = ""
    """Where the catalog is published, e.g. https://getstudioapps.com/catalog.json
    (STUDIOHUB_CATALOG_URL). The hub fetches it into the STUDIOHUB_CATALOG file every
    `catalog_every_hours`, and when an owner asks it to check. Empty: the file is left as it is."""

    catalog_every_hours: int = 6
    """How often the catalog is fetched again (STUDIOHUB_CATALOG_EVERY_HOURS)."""

    run_jobs: bool = True
    """Run the job runner inside the hub process, pushing changes to apps (STUDIOHUB_JOBS=0 turns it off)."""

    smtp_host: str = ""
    """Mail server for invites and password resets. Empty: emails are written to `_hub/outbox/`."""

    smtp_port: int = 587
    smtp_security: str = "starttls"
    """`starttls`, `tls` (implicit, usually port 465) or `none`."""

    smtp_username: str = ""
    smtp_password: str = ""
    mail_from: str = "StudioHub <no-reply@localhost>"

    relay_host: str = ""
    """The Studio Apps sending relay's SMTP server (STUDIOHUB_RELAY_HOST), for accounts whose
    Business > Sending uses the relay. Empty: the relay isn't offered."""

    @property
    def secure_cookies(self) -> bool:
        return self.base_url.startswith("https://")

    @property
    def domain(self) -> str:
        """The bare domain accounts live under in hosted mode, e.g. getstudioapps.com."""
        return (urlsplit(self.base_url).hostname or "").lower()

    @property
    def hub_dir(self) -> Path:
        """StudioHub's own files. `_hub` can never clash with an account, whose names
        are lowercase letters, digits and hyphens only."""
        return self.data_dir / "_hub"

    @property
    def database_path(self) -> Path:
        return self.hub_dir / "hub.db"

    @property
    def keys_dir(self) -> Path:
        return self.hub_dir / "keys"

    @property
    def backup_dir(self) -> Path:
        return self.hub_dir / "backups"

    @property
    def outbox_dir(self) -> Path:
        return self.hub_dir / "outbox"

    @property
    def settings_file(self) -> Path:
        """Settings the setup wizard saved (domain, mail server). They override the environment."""
        return self.hub_dir / "settings.env"

    require_setup_token: bool = False
    """First boot on a server (STUDIOHUB_REQUIRE_SETUP_TOKEN=1, set by the bootstrap script):
    nobody can set up the hub without the one-time token printed on the server."""

    public_ip: str = ""
    """The server's public address, which the domain should point at (STUDIOHUB_PUBLIC_IP)."""

    @classmethod
    def from_env(cls) -> Settings:
        data_dir = Path(os.environ.get("STUDIOHUB_DATA_DIR", "./data")).resolve()
        _overlay(data_dir / "_hub" / "settings.env")
        return cls._from_environment()

    @classmethod
    def _from_environment(cls) -> Settings:
        return cls(
            data_dir=Path(os.environ.get("STUDIOHUB_DATA_DIR", "./data")).resolve(),
            base_url=os.environ.get("STUDIOHUB_BASE_URL", "http://localhost:8090").rstrip("/"),
            web_dir=Path(os.environ.get("STUDIOHUB_WEB_DIR", str(_REPO_WEB))).resolve(),
            hosted=os.environ.get("STUDIOHUB_HOSTED", "0") == "1",
            signup_apps=os.environ.get("STUDIOHUB_SIGNUP_APPS", "all"),
            signup_host=os.environ.get("STUDIOHUB_SIGNUP_HOST", "").strip().lower(),
            support_email=os.environ.get("STUDIOHUB_SUPPORT_EMAIL", "").strip().lower(),
            status_token=os.environ.get("STUDIOHUB_STATUS_TOKEN", ""),
            key_max_age_days=int(os.environ.get("STUDIOHUB_KEY_MAX_AGE_DAYS", "90")),
            backup_every_hours=int(os.environ.get("STUDIOHUB_BACKUP_EVERY_HOURS", "24")),
            backup_keep=int(os.environ.get("STUDIOHUB_BACKUP_KEEP", "14")),
            backup_command=os.environ.get("STUDIOHUB_BACKUP_COMMAND", ""),
            delete_grace_days=int(os.environ.get("STUDIOHUB_DELETE_GRACE_DAYS", "14")),
            registry=os.environ.get("STUDIOHUB_REGISTRY", ""),
            image_verify_command=os.environ.get("STUDIOHUB_IMAGE_VERIFY_COMMAND", ""),
            docker_socket=os.environ.get("STUDIOHUB_DOCKER_SOCKET", "/var/run/docker.sock"),
            docker_network=os.environ.get("STUDIOHUB_DOCKER_NETWORK", "studioapps"),
            host_data_dir=os.environ.get("STUDIOHUB_HOST_DATA_DIR", ""),
            app_uid=int(os.environ.get("STUDIOHUB_APP_UID", "10001")),
            edge_sites_dir=os.environ.get("STUDIOHUB_EDGE_SITES", ""),
            host_edge_sites=os.environ.get("STUDIOHUB_HOST_EDGE_SITES", ""),
            edge_container=os.environ.get("STUDIOHUB_EDGE_CONTAINER", "studioapps-edge"),
            caddy_site=os.environ.get("STUDIOHUB_CADDY_SITE", ":80"),
            hub_upstream=os.environ.get("STUDIOHUB_HUB_UPSTREAM", "127.0.0.1:8090"),
            app_hub_url=os.environ.get("STUDIOHUB_APP_HUB_URL", "").rstrip("/"),
            caddy_extra=os.environ.get("STUDIOHUB_CADDY_EXTRA", ""),
            gateway_ip=os.environ.get("STUDIOHUB_GATEWAY_IP", "172.31.250.2"),
            catalog=os.environ.get("STUDIOHUB_CATALOG", ""),
            catalog_url=os.environ.get("STUDIOHUB_CATALOG_URL", "").strip(),
            catalog_every_hours=int(os.environ.get("STUDIOHUB_CATALOG_EVERY_HOURS", "6")),
            require_setup_token=os.environ.get("STUDIOHUB_REQUIRE_SETUP_TOKEN", "0") == "1",
            public_ip=os.environ.get("STUDIOHUB_PUBLIC_IP", ""),
            run_jobs=os.environ.get("STUDIOHUB_JOBS", "1") == "1",
            smtp_host=os.environ.get("STUDIOHUB_SMTP_HOST", ""),
            smtp_port=int(os.environ.get("STUDIOHUB_SMTP_PORT", "587")),
            smtp_security=os.environ.get("STUDIOHUB_SMTP_SECURITY", "starttls"),
            smtp_username=os.environ.get("STUDIOHUB_SMTP_USERNAME", ""),
            smtp_password=os.environ.get("STUDIOHUB_SMTP_PASSWORD", ""),
            relay_host=os.environ.get("STUDIOHUB_RELAY_HOST", ""),
            mail_from=os.environ.get("STUDIOHUB_MAIL_FROM", "StudioHub <no-reply@localhost>"),
        )


SCREEN_KEYS = frozenset(
    {
        "STUDIOHUB_SMTP_HOST", "STUDIOHUB_SMTP_PORT", "STUDIOHUB_SMTP_SECURITY", "STUDIOHUB_SMTP_USERNAME",
        "STUDIOHUB_SMTP_PASSWORD", "STUDIOHUB_MAIL_FROM", "STUDIOHUB_RELAY_HOST",
        "STUDIOHUB_BACKUP_EVERY_HOURS", "STUDIOHUB_BACKUP_KEEP", "STUDIOHUB_BACKUP_COMMAND",
    }
)  # fmt: skip
"""Settings the Server screen changes (design §9). One set in the server's own environment wins,
and the screen shows it as "set on the server"."""

SET_ON_SERVER: set[str] = set()
"""Which of SCREEN_KEYS the environment set, before the saved settings were loaded."""


def _overlay(path: Path) -> None:
    """Load KEY=value lines (STUDIOHUB_* only) from the hub's saved settings over the environment:
    the domain the wizard chose wins; a Server screen setting the environment set doesn't."""
    # Worked out once per process: after this, the environment also holds the saved values.
    if "STUDIOHUB__SET_ON_SERVER" not in os.environ:
        os.environ["STUDIOHUB__SET_ON_SERVER"] = ",".join(sorted(k for k in SCREEN_KEYS if os.environ.get(k)))
    SET_ON_SERVER.clear()
    SET_ON_SERVER.update(k for k in os.environ["STUDIOHUB__SET_ON_SERVER"].split(",") if k)
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key.startswith("STUDIOHUB_") and not line.lstrip().startswith("#"):
            if key in SET_ON_SERVER:
                continue
            os.environ[key] = value


def save_settings(path: Path, values: dict[str, str]) -> None:
    """Merge `values` into the wizard's settings file, readable by the hub alone."""
    current: dict[str, str] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.strip().partition("=")
            if sep and not line.lstrip().startswith("#"):
                current[key] = value
    current.update({k: v.replace("\n", " ") for k, v in values.items()})
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "# Saved by StudioHub's setup. Overrides the environment.\n" + "".join(
        f"{k}={v}\n" for k, v in sorted(current.items())
    )
    temporary = path.with_suffix(".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.chmod(0o600)
    temporary.replace(path)
