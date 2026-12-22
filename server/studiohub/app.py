"""Application factory."""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta

from fastapi import APIRouter, FastAPI

from . import __version__, emailbrand, errors, web
from .accounts import LoginThrottle
from .api import (
    account,
    app_api,
    apps,
    auth,
    automations,
    backups,
    bar,
    business,
    contacts,
    customers,
    gateway,
    health,
    history,
    home,
    looks,
    server,
    server_settings,
    setup_wizard,
    system,
    teams,
    twostep,
    users,
)
from .config import Settings
from .db import migrate
from .docker import EngineDocker
from .install import prepare
from .jobs import JobRunner, Transport, http
from .mailer import Mailer, configured_mailer
from .runner import Runner
from .security import SafeMailer, SecurityHeaders

log = logging.getLogger("studiohub")


def create_app(
    settings: Settings | None = None, mailer: Mailer | None = None, transport: Transport | None = None
) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        applied = migrate(settings)
        if applied:
            log.info("Applied migrations: %s", ", ".join(applied))
        prepare(settings)
        stop = threading.Event()
        threads = []
        if settings.run_jobs:
            pusher = JobRunner(
                settings,
                transport or http,
                mailer=app.state.mailer,
                sender_factory=getattr(app.state, "mail_sender_factory", None),
                health=True,
                inspector=EngineDocker(settings.docker_socket)
                if os.path.exists(settings.docker_socket)
                else None,
            )
            threads.append(
                threading.Thread(target=pusher.run, args=(stop,), name="studiohub-jobs", daemon=True)
            )
        if settings.run_jobs and os.path.exists(settings.docker_socket):
            installer = Runner(settings, EngineDocker(settings.docker_socket))
            threads.append(
                threading.Thread(target=installer.run, args=(stop,), name="studiohub-runner", daemon=True)
            )
        for started in threads:
            started.start()
        yield
        stop.set()
        for started in threads:
            started.join(timeout=15)

    app = FastAPI(
        title="StudioHub API",
        version=__version__,
        summary="One sign-in, one user list and app management for Studio Apps.",
        lifespan=lifespan,
        openapi_url="/_hub/openapi.json",
        docs_url="/_hub/docs",
        redoc_url=None,
    )
    app.state.settings = settings
    emailbrand.configure(settings.data_dir)
    app.state.login_throttle = LoginThrottle()
    app.state.reset_throttle = LoginThrottle(limit=5, window=timedelta(hours=1))
    app.state.signup_throttle = LoginThrottle(limit=5, window=timedelta(hours=1))
    app.state.mailer = SafeMailer(mailer or configured_mailer(settings))
    errors.install(app)

    hub = APIRouter(prefix="/_hub")
    modules = (
        system,
        auth,
        users,
        apps,
        gateway,
        bar,
        app_api,
        backups,
        account,
        server,
        setup_wizard,
        home,
        looks,
        history,
        business,
        health,
        server_settings,
        automations,
        teams,
        twostep,
        customers,
        contacts,
    )
    for module in modules:
        hub.include_router(module.router)
    hub.include_router(users.recovery_router)
    app.include_router(hub)
    app.include_router(app_api.well_known)
    app.include_router(web.router)  # last: it answers every other GET with the web app
    app.add_middleware(SecurityHeaders)
    return app
