"""Gets a checkout ready to run. VS Code runs this every time you press F5.

Safe to run again and again: each step is skipped unless it is needed.

1. Finds Python 3.12 or later, even when plain `python3` is older (as on a Mac).
2. Creates .venv with it, and installs the server and its dev tools into .venv
   when server/pyproject.toml changes.
3. Finds Node.js 22 or later, even when VS Code was opened from the Dock and so
   didn't get your shell's PATH (nvm, Homebrew, Volta, fnm), and installs the web
   app's packages when web/package-lock.json changes.
4. Builds the web app once if it has never been built.

The web app is then rebuilt on every save by `studiohub serve --dev`, which F5 starts next.

Uses only the standard library and runs with any Python 3.8+, so it can go and find
a newer Python before .venv exists.
"""

from __future__ import annotations

import glob
import hashlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV = ROOT / ".venv"
WINDOWS = os.name == "nt"
VENV_PYTHON = VENV / ("Scripts/python.exe" if WINDOWS else "bin/python")
PYPROJECT = ROOT / "server" / "pyproject.toml"
WEB = ROOT / "web"
LOCKFILE = WEB / "package-lock.json"
# Where npm was found, for `studiohub serve --dev` (see studiohub/devmode.py).
NODE_PATH_FILE = VENV / ".studiohub-node-path"
MIN_PYTHON = (3, 12)
MIN_NODE = 22
HOME = Path.home()


def say(message: str) -> None:
    print(f"[setup] {message}", flush=True)


def fail(message: str) -> None:
    print(f"[setup] ERROR: {message}", file=sys.stderr, flush=True)
    sys.exit(1)


def run(*args: str | Path, cwd: Path = ROOT, env: dict[str, str] | None = None) -> None:
    say("$ " + " ".join(str(a) for a in args))
    # Hides setuptools' "Editable installation" notice, which looks alarming but isn't.
    full_env = {**os.environ, **(env or {}), "PYTHONWARNINGS": "ignore"}
    if subprocess.run([str(a) for a in args], cwd=cwd, env=full_env).returncode != 0:
        fail(f"{Path(str(args[0])).name} failed (see the lines above).")


def fingerprint(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def up_to_date(stamp: Path, source: Path) -> bool:
    return stamp.exists() and stamp.read_text().strip() == fingerprint(source)


def unique(paths: list[str]) -> list[str]:
    seen: list[str] = []
    for p in paths:
        if p and p not in seen:
            seen.append(p)
    return seen


# ---------------------------------------------------------------- Python


def python_version(exe: str | Path) -> tuple[int, int] | None:
    try:
        out = subprocess.run(
            [str(exe), "-c", "import sys; print(sys.version_info[0], sys.version_info[1])"],
            capture_output=True,
            text=True,
            timeout=20,
        ).stdout.split()
        return (int(out[0]), int(out[1]))
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def python_candidates() -> list[str]:
    names = [f"python3.{minor}" for minor in range(20, MIN_PYTHON[1] - 1, -1)] + ["python3", "python"]
    found = [shutil.which(n) or "" for n in names]
    if WINDOWS:
        found += [shutil.which("py") or ""]
        found += sorted(
            glob.glob(str(HOME / "AppData/Local/Programs/Python/Python3*/python.exe")), reverse=True
        )
    else:
        for folder in [
            "/opt/homebrew/bin",
            "/usr/local/bin",
            str(HOME / ".pyenv/shims"),
            *sorted(glob.glob("/Library/Frameworks/Python.framework/Versions/3.*/bin"), reverse=True),
            *sorted(glob.glob(str(HOME / ".pyenv/versions/3.*/bin")), reverse=True),
        ]:
            found += [str(Path(folder) / n) for n in names if (Path(folder) / n).exists()]
    return unique(found)


def find_python() -> str:
    if sys.version_info[:2] >= MIN_PYTHON:
        return sys.executable
    for exe in python_candidates():
        version = python_version(exe)
        if version and version >= MIN_PYTHON:
            return exe
    fail(
        f"StudioHub needs Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]} or later, and the newest one found is "
        f"{sys.version.split()[0]}. Install it from https://www.python.org/downloads/ "
        "(or `brew install python@3.13`), then press F5 again."
    )
    raise AssertionError  # unreachable


def python_ready() -> None:
    # A working .venv on a new enough Python is all that's needed, whatever runs this script.
    # One made with an old or since-removed Python is no use: start it again.
    if VENV_PYTHON.exists() or VENV.exists():
        version = python_version(VENV_PYTHON) if VENV_PYTHON.exists() else None
        if version is None or version < MIN_PYTHON:
            say("The existing .venv is broken or uses an old Python; recreating it.")
            shutil.rmtree(VENV, ignore_errors=True)
    if not VENV_PYTHON.exists():
        python = find_python()
        say(f"Creating .venv with {python}")
        run(python, "-m", "venv", VENV)
    stamp = VENV / ".studiohub-installed"
    if up_to_date(stamp, PYPROJECT):
        say("Python packages are up to date.")
        return
    say("Installing the server and its dev tools into .venv (needs the internet the first time)")
    run(VENV_PYTHON, "-m", "pip", "install", "--quiet", "--upgrade", "pip")
    run(VENV_PYTHON, "-m", "pip", "install", "--quiet", "-e", f"{ROOT / 'server'}[dev]")
    stamp.write_text(fingerprint(PYPROJECT))


# ---------------------------------------------------------------- Node.js


def node_version(folder: Path) -> int | None:
    node = folder / ("node.exe" if WINDOWS else "node")
    try:
        out = subprocess.run([str(node), "--version"], capture_output=True, text=True, timeout=20).stdout
        match = re.match(r"v(\d+)", out.strip())
        return int(match.group(1)) if match else None
    except (OSError, subprocess.SubprocessError):
        return None


def node_folders() -> list[str]:
    on_path = shutil.which("npm")
    folders = [str(Path(on_path).parent) if on_path else ""]
    if WINDOWS:
        folders += [
            r"C:\Program Files\nodejs",
            str(HOME / "AppData/Roaming/nvm"),
            *sorted(glob.glob(str(HOME / "AppData/Roaming/nvm/v*")), reverse=True),
            str(HOME / "AppData/Local/Volta/bin"),
        ]
    else:
        nvm = sorted(
            glob.glob(str(HOME / ".nvm/versions/node/v*/bin")),
            key=lambda p: [int(x) for x in re.findall(r"\d+", Path(p).parent.name)],
            reverse=True,
        )
        fnm = sorted(
            glob.glob(str(HOME / ".local/share/fnm/node-versions/v*/installation/bin"))
            + glob.glob(str(HOME / "Library/Application Support/fnm/node-versions/v*/installation/bin")),
            reverse=True,
        )
        folders += [
            "/opt/homebrew/bin",
            "/usr/local/bin",
            str(HOME / ".volta/bin"),
            *nvm,
            *fnm,
            *sorted(glob.glob("/opt/homebrew/opt/node@*/bin"), reverse=True),
            "/usr/bin",
        ]
    return unique(folders)


def find_node_folder() -> Path:
    npm_name = "npm.cmd" if WINDOWS else "npm"
    newest: int | None = None
    for folder in map(Path, node_folders()):
        if not (folder / npm_name).exists():
            continue
        version = node_version(folder)
        if version is None:
            continue
        if version >= MIN_NODE:
            return folder
        newest = max(newest or 0, version)
    if newest:
        fail(
            f"StudioHub needs Node.js {MIN_NODE} or later; the newest one found is {newest}. "
            "Install the current LTS from https://nodejs.org (or `nvm install 22`), then press F5 again."
        )
    fail(
        f"Node.js wasn't found. Install Node.js {MIN_NODE} or later from https://nodejs.org, "
        "then restart VS Code and press F5 again."
    )
    raise AssertionError  # unreachable


def web_ready() -> None:
    folder = find_node_folder()
    npm = folder / ("npm.cmd" if WINDOWS else "npm")
    # npm runs `node` by name, so put the folder we found first on PATH for it.
    env = {"PATH": str(folder) + os.pathsep + os.environ.get("PATH", "")}
    NODE_PATH_FILE.write_text(str(folder))
    stamp = WEB / "node_modules" / ".studiohub-installed"
    if up_to_date(stamp, LOCKFILE):
        say("Web packages are up to date.")
    else:
        say(f"Installing the web app's packages with {npm}")
        run(npm, "ci", "--no-audit", "--no-fund", cwd=WEB, env=env)
        stamp.write_text(fingerprint(LOCKFILE))
    if not (WEB / "dist" / "app.js").exists():
        say("Building the web app for the first time")
        run(npm, "run", "build", cwd=WEB, env=env)


if __name__ == "__main__":
    python_ready()
    web_ready()
    say("Ready.")
