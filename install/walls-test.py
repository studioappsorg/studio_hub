#!/usr/bin/env python3
"""Walls between apps, for real: every app in the catalog, on a server that's already running.

Starts StudioHub 0.9.4 (or --from-hub), installs every app, and swaps it for the one
being tested. It should give each app a user of its own, leaving nothing lost and nothing readable
by another app. Then a backup is restored, and an app removed and installed again.

It needs Docker, takes the studioapps network and makes containers, so run it on a throwaway
machine (it's a job in .github/workflows/ci.yml):

    sudo install/walls-test.py --hub-image studiohub:test
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

# 0.9.4, the last without walls: what a server being updated may still have.
BEFORE_WALLS = "ghcr.io/studioappsorg/studiohub@sha256:99987d36436b9c145e02099752eecf5283f653a676912ee6d98bc8f76b9e68d4"
ROOT = Path(__file__).resolve().parent.parent
CATALOG = json.loads((ROOT / "catalog/catalog.json").read_text())
DATA = Path("/tmp/studiohub-walls/data")
WHO = "acme-bakery"
HUB = "http://127.0.0.1:8090"

jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
csrf = ""


def docker(*args: str, check: bool = True) -> str:
    done = subprocess.run(["docker", *args], capture_output=True, text=True)
    if check and done.returncode:
        bad(f"docker {' '.join(args)[:200]}: {done.stderr.strip()[-500:]}")
    return (done.stdout if check else done.stdout + done.stderr).strip()


def ok(what: str) -> None:
    print(f"  ok {what}", flush=True)


def bad(what: str) -> None:
    print(f"  FAILED {what}", flush=True)
    for name in ["hub", *containers().values()]:
        print(f"--- {name}\n{docker('logs', '--tail', '40', name, check=False)}", flush=True)
    sys.exit(1)


def containers() -> dict[str, str]:
    """Each app's running container."""
    done = subprocess.run(["docker", "ps", "--format", "{{.Names}}"], capture_output=True, text=True)
    names = done.stdout.split()
    return {slug: name for slug in SLUGS for name in names if name.startswith(f"{slug}-")}


def call(method: str, path: str, body: object = None) -> dict:
    request = urllib.request.Request(HUB + "/_hub" + path, method=method)
    request.add_header("X-CSRF-Token", csrf)
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        request.add_header("Content-Type", "application/json")
    try:
        with opener.open(request, data, timeout=120) as answer:
            return json.loads(answer.read() or b"{}")
    except urllib.error.HTTPError as exc:
        bad(f"{method} {path}: {exc.code} {exc.read().decode()[:500]}")
        raise


def start_hub(image: str) -> None:
    docker("rm", "-f", "hub", check=False)
    env = {
        "STUDIOHUB_BASE_URL": "http://localhost",
        "STUDIOHUB_REGISTRY": "ghcr.io/studioappsorg/",
        "STUDIOHUB_CATALOG": "/data/_hub/catalog.json",
        "STUDIOHUB_HOST_DATA_DIR": str(DATA),
        "STUDIOHUB_DOCKER_NETWORK": "studioapps",
        "STUDIOHUB_HUB_UPSTREAM": "studiohub-app:8090",
        "STUDIOHUB_APP_HUB_URL": "http://studiohub-app:8090",
        "STUDIOHUB_GATEWAY_IP": "172.31.250.2",
    }
    flags = [part for key, value in env.items() for part in ("-e", f"{key}={value}")]
    docker(
        "run", "-d", "--name", "hub", "--network", "studioapps", "--network-alias", "studiohub-app",
        "-p", "127.0.0.1:8090:8090", "-v", f"{DATA}:/data", "-v", "/var/run/docker.sock:/var/run/docker.sock",
        *flags, image, "studiohub", "serve", "--host", "0.0.0.0", "--port", "8090",
    )  # fmt: skip
    for _ in range(60):
        try:
            urllib.request.urlopen(HUB + "/_hub/health", timeout=2)
            return
        except OSError:
            time.sleep(1)
    bad(f"{image} didn't start")


def sql(query: str) -> list[list]:
    code = f"import sqlite3,json; print(json.dumps(sqlite3.connect('/data/_hub/hub.db').execute({query!r}).fetchall()))"
    return json.loads(docker("exec", "hub", "python", "-c", code))


def wait(what: str, done, seconds: int = 300) -> None:
    for _ in range(seconds // 2):
        if done():
            return
        time.sleep(2)
    print(json.dumps(sql("SELECT type, slug, status, log FROM installs"), indent=1))
    print(json.dumps(sql("SELECT type, status, last_error FROM jobs WHERE status != 'done'"), indent=1))
    bad(f"{what}: not after {seconds} seconds")


def installs(kind: str, slug: str) -> None:
    job = call("POST", "/server/installs", {"type": kind, "slug": slug})["id"]
    finished = lambda: sql(f"SELECT status FROM installs WHERE id = '{job}'")[0][0] not in ("pending", "running")  # noqa: E731
    wait(f"{kind} {slug}", finished)
    status, log = sql(f"SELECT status, log FROM installs WHERE id = '{job}'")[0]
    if status != "done":
        bad(f"{kind} {slug}: {log}")


def settled() -> None:
    """Every call the hub owes an app has been made, and worked."""
    wait("the hub's calls to its apps", lambda: not sql("SELECT 1 FROM jobs WHERE status NOT IN ('done')"))


def as_app(slug: str, code: str) -> str:
    return docker("exec", containers()[slug], "python", "-c", code, check=False)


LOOK = """
import os
seen = []
for top in {tops!r}:
    for root, _, files in os.walk(top):
        for name in files:
            try:
                open(os.path.join(root, name), 'rb').read(1)
                seen.append(os.path.join(root, name))
            except OSError:
                pass
print(len(seen), *seen[:3])
"""


def can_read(slug: str, *tops: str) -> str:
    return as_app(slug, LOOK.format(tops=list(tops)))


def check_walls() -> None:
    users = {s: docker("inspect", "-f", "{{.Config.User}}", c) for s, c in containers().items()}
    if len(users) != len(SLUGS) or len(set(users.values())) != len(SLUGS) or "10001" in str(users.values()):
        bad(f"every app should have a user of its own: {users}")
    ok(f"each has a user of its own: {users}")
    for slug in SLUGS:
        mine = [f"/data/_apps/{slug}", f"/data/{WHO}/{slug}"]
        others = [f"/data/{part}/{s}" for s in SLUGS if s != slug for part in ("_apps", WHO)]
        found = can_read(slug, *others, "/data/_hub", "/data/_backups", "/data/_restore")
        if found != "0":
            bad(f"{slug} can read what isn't its own: {found}")
        code = (
            f"import os\nfor d in {mine!r}:\n  open(d+'/.t','w').close(); os.remove(d+'/.t')\n"
            f"  for r,ds,fs in os.walk(d):\n    for f in fs: open(os.path.join(r,f),'r+b').close()\nprint('fine')"
        )
        answer = as_app(slug, code)
        if answer != "fine":
            bad(f"{slug} should be able to use its own files: {answer}")
        answer = as_app(slug, f"import os; os.mkdir('/data/{WHO}/mischief')")
        if "PermissionError" not in answer:
            bad(f"{slug} shouldn't be able to make folders in the account's: {answer}")
    ok("each can use all its own files, and none of another's, the hub's or the backups'")
    for slug, name in containers().items():
        # As the hub asks it. (Docker's own check isn't used: Campaign's is refused, with or without walls.)
        port = next(e.get("port", 8080) for e in CATALOG if e["slug"] == slug)
        code = f"import urllib.request; print(urllib.request.urlopen('http://{name}:{port}/_studio/health').status)"
        wait(f"{slug} healthy", lambda code=code: docker("exec", "hub", "python", "-c", code, check=False) == "200", 60)
        said = docker("logs", name, check=False)
        for trouble in ("PermissionError", "readonly database", "unable to open database"):
            if trouble in said:
                bad(f"{slug} is in trouble: {trouble}")
    ok("each is healthy, with no trouble in its log")


def main() -> None:
    global csrf, SLUGS
    catalog = CATALOG
    parser = argparse.ArgumentParser()
    parser.add_argument("--hub-image", required=True)
    parser.add_argument("--from-hub", default=BEFORE_WALLS)
    args = parser.parse_args()
    if os.geteuid():
        sys.exit("Run this as root.")
    SLUGS = [e["slug"] for e in catalog if e["slug"] != "_hub"]

    for name in ["hub", *containers().values()]:
        docker("rm", "-f", name, check=False)
    shutil.rmtree(DATA.parent, ignore_errors=True)
    (DATA / "_hub").mkdir(parents=True)
    (DATA / "_hub/catalog.json").write_text(json.dumps(catalog))
    docker("network", "create", "--subnet", "172.31.250.0/24", "studioapps", check=False)

    print("a server with every app, before walls")
    start_hub(args.from_hub)
    owner = {
        "business_name": "Acme Bakery", "username": WHO, "name": "Ada Owner",
        "email": "ada@example.com", "password": "correct horse battery",
    }  # fmt: skip
    call("POST", "/setup", owner)
    csrf = call("GET", "/session")["csrf_token"]
    for slug in SLUGS:
        installs("install_app", slug)
    settled()
    ok(f"{len(SLUGS)} apps installed and turned on")
    walled_already = sql("SELECT 1 FROM server_state WHERE key LIKE 'app_walled:%'")
    if not walled_already:
        if can_read("contact", "/data/_apps/ledger", "/data/_apps/mail").startswith("0"):
            bad("the test is wrong: before walls, one app could read another's files")
        ok("one app can read another's files, as they could")

    print("the new StudioHub")
    files = {str(p.relative_to(DATA)) for p in DATA.rglob("*") if p.suffix == ".db"}
    old = containers()
    start_hub(args.hub_image)
    if containers() != old:
        bad("starting the hub shouldn't change the apps by itself")
    wait("every app moved", lambda: len(sql("SELECT 1 FROM server_state WHERE key LIKE 'app_walled:%'")) == len(SLUGS), 600)
    wait("the old containers gone", lambda: not sql("SELECT 1 FROM installs WHERE status IN ('pending', 'running')"))
    gone = files - {str(p.relative_to(DATA)) for p in DATA.rglob("*")}
    if gone:
        bad(f"files went missing: {gone}")
    check_walls()

    print("a backup, and putting it back")
    backup = call("POST", "/backups")["id"]
    call("POST", f"/backups/{backup}/restore", {"confirm": True})
    check_walls()

    print("removed and installed again")
    installs("remove_app", "contact")
    installs("install_app", "contact")
    settled()
    check_walls()

    print("the hub restarted")
    start_hub(args.hub_image)
    check_walls()
    print("All passed.")


SLUGS: list[str] = []
if __name__ == "__main__":
    main()
