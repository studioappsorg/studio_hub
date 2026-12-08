#!/usr/bin/env bash
# shellcheck disable=SC2015  # "A && B || bad" is meant: fail unless both checks pass
# MailStudio installed and running behind StudioHub, for real: bootstrap.sh sets up the shared
# Caddy and StudioHub, the catalog offers MailStudio, the runner installs it, and the owner
# opens it through the hub's sign-in and uses it.
#
# It takes over ports 80 and 443, /opt/studioapps and the studioapps network, so run it on a
# throwaway VM, never on a server in use:
#
#   sudo install/mail-test.sh --hub-image studiohub:test --mail-image mailstudio:test \
#        [--edge-script ../studio-edge/edge.sh] [--pull]
#
# Without --pull the images must already be on this machine, and the runner's image pull and
# registry check are skipped (everything after them is real). With --pull, give images pinned
# by digest from the registry (e.g. ghcr.io/studioappsorg/mailstudio@sha256:…) to test that too.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
HUB_IMAGE=""
MAIL_IMAGE=""
EDGE_SCRIPT=""
PULL=0
while [ $# -gt 0 ]; do
  case "$1" in
    --hub-image) HUB_IMAGE="$2"; shift 2 ;;
    --mail-image) MAIL_IMAGE="$2"; shift 2 ;;
    --edge-script) EDGE_SCRIPT="$2"; shift 2 ;;
    --pull) PULL=1; shift ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done
[ -n "$HUB_IMAGE" ] && [ -n "$MAIL_IMAGE" ] || { echo "Usage: $0 --hub-image IMAGE --mail-image IMAGE" >&2; exit 2; }
[ "$(id -u)" = 0 ] || { echo "Run this as root." >&2; exit 1; }

HUB_DIR=/opt/studioapps/studiohub
HOST=127.0.0.1
JAR="$(mktemp)"
PASSED=0
OWNER='{"business_name":"Acme Bakery","username":"acme-bakery","name":"Ada Owner","email":"ada@example.com","password":"correct horse battery"}'

ok() { PASSED=$((PASSED + 1)); printf '  \033[32mok\033[0m %s\n' "$*"; }
bad() { printf '  \033[31mFAILED\033[0m %s\n' "$*" >&2; exit 1; }
hub() { docker compose --project-directory "$HUB_DIR" -f "$HUB_DIR/compose.yml" "$@"; }
json() { python3 -c "import json,sys; print(json.load(sys.stdin)$1)"; }
web() { local method="$1" path="$2"; shift 2; curl -s -b "$JAR" -c "$JAR" -X "$method" "http://$HOST$path" "$@"; }
code() { local path="$1"; shift; curl -s -o /dev/null -w '%{http_code}' -b "$JAR" "http://$HOST$path" "$@"; }
sql() { hub exec -T hub python -c "import sqlite3; print(sqlite3.connect('$1').execute(\"$2\").fetchone()[0])"; }

clean() {
  docker ps -aq --filter "name=^mail-" | xargs -r docker rm -f >/dev/null
  docker rm -f t-neighbour >/dev/null 2>&1 || true
  [ -f "$HUB_DIR/compose.yml" ] && hub down >/dev/null 2>&1 || true
  docker rm -f studioapps-edge >/dev/null 2>&1 || true
  docker network rm studioapps >/dev/null 2>&1 || true
  rm -rf /opt/studioapps
}
trap 'rm -f "$JAR"' EXIT
clean

echo "a fresh server"
args=(--image "$HUB_IMAGE")
[ -n "$EDGE_SCRIPT" ] && args+=(--edge-script "$EDGE_SCRIPT")
out="$(STUDIOHUB_PUBLIC_IP=$HOST bash "$ROOT/install/bootstrap.sh" "${args[@]}" --catalog-url "https://127.0.0.1/none" 2>&1)" ||
  bad "bootstrap failed: $out"
setup_code="$(sed -n 's/^ *Setup code: *//p' <<<"$out")"
owner="$(python3 -c "import json,sys; d=json.loads(sys.argv[1]); d['token']=sys.argv[2]; print(json.dumps(d))" "$OWNER" "$setup_code")"
web POST /_hub/setup -H 'Content-Type: application/json' -d "$owner" | json '["user"]["email"]' | grep -q ada@example.com ||
  bad "setup should make the owner"
ok "bootstrap.sh and the setup code make a hub with an owner"

echo "the catalog"
# What the published catalog would hold, with this machine's MailStudio image.
image="$MAIL_IMAGE"
[ "$PULL" = 1 ] || image="ghcr.io/studioappsorg/mailstudio@sha256:$(docker image inspect -f '{{.Id}}' "$MAIL_IMAGE" | sed 's/^sha256://')"
python3 - "$image" >"$HUB_DIR/data/_hub/catalog.json" <<'PY'
import json, sys
print(json.dumps([{"slug": "mail", "name": "MailStudio", "version": "0.9.1", "image": sys.argv[1], "port": 8080,
                   "description": "Email campaigns and newsletters.",
                   "env": {"MAILSTUDIO_BASE_URL": "{public_url}/{slug}"}}]))
PY
csrf="$(web GET /_hub/session | json '["csrf_token"]')"
listed="$(web GET /_hub/server/catalog)"
[ "$(json '["data"][0]["name"]' <<<"$listed")" = MailStudio ] && [ "$(json '["data"][0]["installed"]' <<<"$listed")" = False ] ||
  bad "the catalog should offer MailStudio, not installed: $listed"
ok "Account > Apps offers MailStudio, not installed yet"

echo "installing"
if [ "$PULL" = 1 ]; then
  web POST /_hub/server/installs -H "X-CSRF-Token: $csrf" -H 'Content-Type: application/json' \
    -d '{"type":"install_app","slug":"mail"}' >/dev/null
  for _ in $(seq 1 120); do
    [ "$(web GET /_hub/server/installs | json '["data"][0]["status"]')" = "done" ] && break
    sleep 2
  done
else
  # The runner's own install, with real Docker; only the pull and the registry check are skipped.
  hub exec -T hub python - "$MAIL_IMAGE" <<'PY'
import sys
from studiohub import runner
from studiohub.config import Settings
from studiohub.db import connect, transaction
from studiohub.docker import EngineDocker

class LocalImages(EngineDocker):
    def pull(self, image: str) -> None:  # already on this machine
        pass

runner.check_image = lambda settings, image: None
runner.Runner._container_name = lambda self, slug, image: f"{slug}-local"  # named after the digest normally
settings = Settings.from_env()
conn = connect(settings.database_path)
with transaction(conn):
    job = runner.request(conn, "install_app", "mail", sys.argv[1])
done = runner.Runner(settings, LocalImages(settings.docker_socket)).tick()
row = conn.execute("SELECT status, log FROM installs WHERE id = ?", (job,)).fetchone()
print(row["log"])
sys.exit(0 if row["status"] == "done" else 1)
PY
fi
listed="$(web GET /_hub/server/catalog)"
[ "$(json '["data"][0]["installed"]' <<<"$listed")" = True ] || bad "MailStudio should be installed: $listed"
ok "the runner installs MailStudio: started, healthy, registered and turned on"
container="$(docker ps --filter "name=^mail-" --format '{{.Names}}' | head -n 1)"
user="$(docker inspect -f '{{.Config.User}}' "$container" | cut -d: -f1)"
[ "${user:-0}" -gt 10001 ] || bad "MailStudio should run as a user of its own"
docker inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}' "$container" | grep -q studioapps ||
  bad "MailStudio should be on the studioapps network"
grep -q "handle /mail/\*" /opt/studioapps/edge/sites/studiohub.caddy || bad "the hub's site should route /mail/"
ok "it runs as its own user on the shared network, and the shared Caddy routes /mail/ through the hub"

for _ in $(seq 1 30); do
  pending="$(sql /data/_hub/hub.db "SELECT COUNT(*) FROM jobs WHERE status = 'pending'")"
  [ "$pending" = 0 ] && break
  sleep 1
done
[ "$(sql /data/_hub/hub.db "SELECT COUNT(*) FROM jobs WHERE type = 'provision' AND status = 'done'")" = 1 ] ||
  bad "the hub's signed provision call should have worked: $(sql /data/_hub/hub.db "SELECT log FROM jobs WHERE type = 'provision'")"
db="$HUB_DIR/data/acme-bakery/mail/mailstudio.db"
[ -f "$db" ] && [ "$(stat -c %u "$HUB_DIR/data/acme-bakery/mail")" = "$user" ] || bad "its folder in the account should be MailStudio's"
[ -f "$HUB_DIR/data/_apps/mail/mailstudio.db" ] && [ "$(stat -c %u "$HUB_DIR/data/_apps/mail")" = "$user" ] ||
  bad "MailStudio's own folder, /data/_apps/mail/, should hold its main database"
ok "the account's data is in /data/acme-bakery/mail/, MailStudio's own in /data/_apps/mail/, both MailStudio's"
[ "$(sql /data/_hub/hub.db "SELECT COUNT(*) FROM jobs WHERE type = 'user' AND status = 'done'")" -ge 1 ] &&
  [ "$(sql /data/_apps/mail/mailstudio.db "SELECT m.role FROM users u JOIN account_members m ON m.user_id = u.id WHERE u.hub_user_id IS NOT NULL")" = owner ] ||
  bad "the hub should have told MailStudio about the owner"
ok "the hub tells MailStudio about the owner, with the Owner role"
for _ in $(seq 1 40); do
  [ "$(sql /data/_hub/hub.db "SELECT COUNT(*) FROM events WHERE type = 'started'")" -ge 1 ] && break
  sleep 2
done
[ "$(sql /data/_hub/hub.db "SELECT version FROM apps WHERE slug = 'mail'")" = 0.9.1 ] &&
  [ "$(sql /data/_hub/hub.db "SELECT COUNT(*) FROM events WHERE type = 'started'")" -ge 1 ] ||
  bad "MailStudio should report its version to the hub"
ok "MailStudio reports its version to the hub"

echo "using it"
dashboard="$(web GET /_hub/me/apps)"
grep -q '"mail"' <<<"$dashboard" || bad "the owner should see MailStudio on the dashboard: $dashboard"
ok "the owner can open MailStudio straight away"
page="$(web GET /mail/ -H 'Accept: text/html')"
grep -q 'window.__STUDIO__ = {"base": "/mail", "hub": true}' <<<"$page" && grep -q '/_hub/bar.js' <<<"$page" ||
  bad "MailStudio's page should be served under /mail with the hub's bar: $page"
[ "$(code /mail/app.js)" = 200 ] || bad "its script should load from /mail/app.js"
ok "MailStudio's web app loads at /mail/, with the hub's bar"
status="$(web GET /mail/api/v1/auth/status)"
[ "$(json '["user"]["user"]["email"]' <<<"$status")" = ada@example.com ] && [ "$(json '["hub"]' <<<"$status")" = True ] ||
  bad "MailStudio should know who's signed in to the hub: $status"
ok "MailStudio knows who's signed in, from the hub, with no login of its own"
made="$(web POST /mail/api/v1/lists -H "X-CSRF-Token: $csrf" -H 'Content-Type: application/json' -d '{"name":"Customers"}')"
[ "$(json '["name"]' <<<"$made")" = Customers ] || bad "the owner should be able to make a list: $made"
[ "$(code /mail/api/v1/lists -X POST -H 'Content-Type: application/json' -d '{"name":"Nope"}')" = 403 ] ||
  bad "a change without the hub's security token should be refused"
[ "$(hub exec -T hub python -c "import sqlite3; print(sqlite3.connect('/data/acme-bakery/mail/mailstudio.db').execute('SELECT name FROM lists').fetchone()[0])")" = Customers ] ||
  bad "the list should be in the account's own database"
ok "changes work with the hub's security token, are refused without it, and land in the account's database"
[ "$(code /mail/u/not-a-real-token)" != 401 ] && [ "$(code /mail/u/not-a-real-token)" != 302 ] ||
  bad "unsubscribe pages should work without signing in"
ok "unsubscribe pages are public"

echo "keeping out"
web POST /_hub/logout -H "X-CSRF-Token: $csrf" >/dev/null || true
[ "$(code /mail/ -H 'Accept: text/html')" = 302 ] || bad "signed out, /mail/ should send the browser to sign in"
ok "signed out, /mail/ sends the browser to the hub's sign-in"
forged="$(docker run --rm --name t-neighbour --network studioapps "$HUB_IMAGE" python -c "
import urllib.request, urllib.error
r = urllib.request.Request('http://$container:8080/mail/api/v1/lists', headers={
    'X-Studio-Account': 'acme-bakery', 'X-Studio-User': 'usr_x', 'X-Studio-Email': 'x@x.co', 'X-Studio-Role': 'owner'})
try:
    urllib.request.urlopen(r)
    print('let in')
except urllib.error.HTTPError as e:
    print(e.code)")"
[ "$forged" = 403 ] || bad "another container mustn't be able to pretend to be the gateway: $forged"
ok "another container on the network can't pretend to be the gateway"

echo
echo "All $PASSED MailStudio checks passed. Clean up with: rm -rf /opt/studioapps (and the containers)"
