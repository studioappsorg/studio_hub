"""`studiohub serve --dev`: what F5 in VS Code runs.

Builds the web app, keeps rebuilding it on save, and opens the browser once the
server answers. Doing this here, rather than in VS Code tasks, means F5 never waits
on a background task, and stopping the debugger stops the watcher too.
"""

from __future__ import annotations

import atexit
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "web"


def start_web_watch() -> None:
    """Runs `npm run dev` and returns once the first build has finished."""
    env = {**os.environ, "STUDIOHUB_DEV_PARENT": "1"}
    # scripts/dev-setup.py records where it found npm, which may not be on VS Code's PATH
    # (Node from nvm or Homebrew, with VS Code opened from the Dock).
    recorded = Path(sys.prefix) / ".studiohub-node-path"
    if recorded.exists():
        env["PATH"] = recorded.read_text().strip() + os.pathsep + env.get("PATH", "")
    npm = shutil.which("npm", path=env.get("PATH"))
    if npm is None or not (WEB / "package.json").exists():
        print("[dev] npm or the web folder wasn't found; serving the web app as last built.", flush=True)
        return
    proc = subprocess.Popen(
        [npm, "run", "dev"],
        cwd=WEB,
        # The watcher exits when this pipe closes, i.e. whenever this process ends.
        stdin=subprocess.PIPE,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    atexit.register(_stop, proc)
    built = threading.Event()

    def relay() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            print(f"[web] {line}", end="", flush=True)
            if "build finished" in line:
                built.set()
        built.set()

    threading.Thread(target=relay, daemon=True).start()
    if not built.wait(timeout=120):
        print("[dev] The web build is taking a while; starting the server anyway.", flush=True)


def open_browser_when_ready(url: str) -> None:
    """Opens `url` in the default browser as soon as the server answers."""

    def wait_then_open() -> None:
        health = url.rstrip("/") + "/_hub/health"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for _ in range(120):
            try:
                opener.open(health, timeout=2).close()
            except OSError:
                time.sleep(0.5)
                continue
            print(f"[dev] Opening {url}", flush=True)
            webbrowser.open(url)
            return

    threading.Thread(target=wait_then_open, daemon=True).start()


def _stop(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is None:
        if sys.platform == "win32":
            # npm on Windows runs node in a child process; take the whole tree down.
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
        else:
            proc.terminate()
