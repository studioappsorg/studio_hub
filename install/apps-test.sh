#!/usr/bin/env bash
# shellcheck disable=SC2015  # "A && B || bad" is meant: fail unless both checks pass
# Two Studio apps installed and running behind StudioHub on one server, for real: bootstrap.sh
# sets up the shared Caddy and StudioHub, the catalog offers MailStudio and LedgerStudio, the
# runner installs both, and the owner opens and uses each through the hub's sign-in.
#
# It takes over ports 80 and 443, /opt/studioapps and the studioapps network, so run it on a
# throwaway VM, never on a server in use:
#
#   sudo install/apps-test.sh --hub-image studiohub:test --mail-image mailstudio:test \
#        --ledger-image ledgerstudio:test [--edge-script ../studio-edge/edge.sh] [--pull]
#
# Without --pull the images must already be on this machine, and the runner's image pull and
# registry check are skipped (everything after them is real). With --pull, give images pinned
# by digest from the registry (e.g. ghcr.io/studioappsorg/ledgerstudio@sha256:…) to test that too.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
HUB_IMAGE=""
MAIL_IMAGE=""
LEDGER_IMAGE=""
EDGE_SCRIPT=""
PULL=0
while [ $# -gt 0 ]; do
  case "$1" in
    --hub-image) HUB_IMAGE="$2"; shift 2 ;;
    --mail-image) MAIL_IMAGE="$2"; shift 2 ;;
    --ledger-image) LEDGER_IMAGE="$2"; shift 2 ;;
    --edge-script) EDGE_SCRIPT="$2"; shift 2 ;;
    --pull) PULL=1; shift ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done
[ -n "$HUB_IMAGE" ] && [ -n "$MAIL_IMAGE" ] && [ -n "$LEDGER_IMAGE" ] ||
  { echo "Usage: $0 --hub-image IMAGE --mail-image IMAGE --ledger-image IMAGE" >&2; exit 2; }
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
pinned() {  # the image as the published catalog would name it
  if [ "$PULL" = 1 ]; then echo "$2"; else
    echo "ghcr.io/studioappsorg/$1@sha256:$(docker image inspect -f '{{.Id}}' "$2" | sed 's/^sha256://')"; fi
}

clean() {
  docker ps -aq --filter "name=^mail-" --filter "name=^ledger-" | xargs -r docker rm -f >/dev/null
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
python3 - "$(pinned mailstudio "$MAIL_IMAGE")" "$(pinned ledgerstudio "$LEDGER_IMAGE")" >"$HUB_DIR/data/_hub/catalog.json" <<'PY'
import json, sys
print(json.dumps([
    {"slug": "mail", "name": "MailStudio", "version": "0.9.1", "image": sys.argv[1], "port": 8080,
     "description": "Email campaigns and newsletters.", "env": {"MAILSTUDIO_BASE_URL": "{public_url}/{slug}"}},
    {"slug": "ledger", "name": "LedgerStudio", "version": "0.9.17", "image": sys.argv[2], "port": 8080,
     "description": "Simple, free bookkeeping.", "env": {"LEDGERSTUDIO_BASE_URL": "{public_url}/{slug}"}},
]))
PY
csrf="$(web GET /_hub/session | json '["csrf_token"]')"
listed="$(web GET /_hub/server/catalog)"
[ "$(json '["data"]' <<<"$listed" | grep -o "'name': '[A-Za-z]*'" | sort | tr '\n' ' ')" = "'name': 'LedgerStudio' 'name': 'MailStudio' " ] ||
  bad "the catalog should offer MailStudio and LedgerStudio: $listed"
ok "Account > Apps offers MailStudio and LedgerStudio"

echo "installing both"
install_app() {  # slug image
  if [ "$PULL" = 1 ]; then
    web POST /_hub/server/installs -H "X-CSRF-Token: $csrf" -H 'Content-Type: application/json' \
      -d "{\"type\":\"install_app\",\"slug\":\"$1\"}" >/dev/null
    for _ in $(seq 1 120); do
      [ "$(web GET /_hub/server/installs | json '["data"][0]["status"]')" = "done" ] && break
      sleep 2
    done
  else
    # The runner's own install, with real Docker; only the pull and the registry check are skipped.
    hub exec -T hub python - "$1" "$2" <<'PY'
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
    job = runner.request(conn, "install_app", sys.argv[1], sys.argv[2])
runner.Runner(settings, LocalImages(settings.docker_socket)).tick()
row = conn.execute("SELECT status, log FROM installs WHERE id = ?", (job,)).fetchone()
print(row["log"])
sys.exit(0 if row["status"] == "done" else 1)
PY
  fi
}
install_app mail "$MAIL_IMAGE" >/dev/null || bad "MailStudio didn't install"
install_app ledger "$LEDGER_IMAGE" >/dev/null || bad "LedgerStudio didn't install"
listed="$(web GET /_hub/server/catalog)"
[ "$(grep -o "'installed': True" <<<"$(json '["data"]' <<<"$listed")" | wc -l)" = 2 ] ||
  bad "both apps should be installed: $listed"
ok "the runner installs both: started, healthy, registered and turned on"
container="$(docker ps --filter "name=^ledger-" --format '{{.Names}}' | head -n 1)"
user="$(docker inspect -f '{{.Config.User}}' "$container" | cut -d: -f1)"
[ "${user:-0}" -gt 10001 ] || bad "LedgerStudio should run as a user of its own"
docker inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}' "$container" | grep -q studioapps ||
  bad "LedgerStudio should be on the studioapps network"
grep -q "handle /mail/\*" /opt/studioapps/edge/sites/studiohub.caddy && grep -q "handle /ledger/\*" /opt/studioapps/edge/sites/studiohub.caddy ||
  bad "the hub's site should route /mail/ and /ledger/"
ok "LedgerStudio runs as its own user on the shared network, and the shared Caddy routes /mail/ and /ledger/"

for _ in $(seq 1 30); do
  [ "$(sql /data/_hub/hub.db "SELECT COUNT(*) FROM jobs WHERE status = 'pending'")" = 0 ] && break
  sleep 1
done
[ "$(sql /data/_hub/hub.db "SELECT COUNT(*) FROM jobs WHERE type = 'provision' AND status = 'done'")" = 2 ] ||
  bad "the hub's signed provision calls should have worked: $(sql /data/_hub/hub.db "SELECT group_concat(log, ' | ') FROM jobs WHERE type = 'provision'")"
[ -d "$HUB_DIR/data/acme-bakery/ledger" ] && [ "$(stat -c %u "$HUB_DIR/data/acme-bakery/ledger")" = "$user" ] ||
  bad "the account's ledger folder should be LedgerStudio's"
[ -f "$HUB_DIR/data/_apps/ledger/ledgerstudio.db" ] && [ "$(stat -c %u "$HUB_DIR/data/_apps/ledger")" = "$user" ] ||
  bad "LedgerStudio's own folder, /data/_apps/ledger/, should hold its main database"
ok "the account's books go in /data/acme-bakery/ledger/, LedgerStudio's own data in /data/_apps/ledger/"
[ "$(sql /data/_apps/ledger/ledgerstudio.db "SELECT m.role FROM users u JOIN account_members m ON m.user_id = u.id WHERE u.hub_user_id IS NOT NULL")" = owner ] ||
  bad "the hub should have told LedgerStudio about the owner"
ok "the hub tells LedgerStudio about the owner, with the Owner role"
for _ in $(seq 1 40); do
  [ "$(sql /data/_hub/hub.db "SELECT COUNT(*) FROM events WHERE type = 'started'")" -ge 2 ] && break
  sleep 2
done
[ "$(sql /data/_hub/hub.db "SELECT version FROM apps WHERE slug = 'ledger'")" = 0.9.17 ] ||
  bad "LedgerStudio should report its version to the hub"
ok "LedgerStudio reports its version to the hub"

echo "using LedgerStudio"
dashboard="$(web GET /_hub/me/apps)"
grep -q '"mail"' <<<"$dashboard" && grep -q '"ledger"' <<<"$dashboard" || bad "the owner should see both apps: $dashboard"
ok "the owner's dashboard shows both apps"
page="$(web GET /ledger/ -H 'Accept: text/html')"
grep -q 'window.__STUDIO__ = {"base": "/ledger", "hub": true}' <<<"$page" && grep -q '/_hub/bar.js' <<<"$page" ||
  bad "LedgerStudio's page should be served under /ledger with the hub's bar: $page"
[ "$(code /ledger/app.js)" = 200 ] && [ "$(code /ledger/styles.css)" = 200 ] || bad "its script and styles should load from /ledger/"
ok "LedgerStudio's web app loads at /ledger/, with the hub's bar"
status="$(web GET /ledger/api/v1/auth/status)"
[ "$(json '["user"]["user"]["email"]' <<<"$status")" = ada@example.com ] && [ "$(json '["hub"]' <<<"$status")" = True ] &&
  [ "$(json '["user"]["can_create_entities"]' <<<"$status")" = True ] ||
  bad "LedgerStudio should know who's signed in to the hub, as the account's owner: $status"
ok "LedgerStudio knows who's signed in, from the hub, with no login of its own"
made="$(web POST /ledger/api/v1/entities -H "X-CSRF-Token: $csrf" -H 'Content-Type: application/json' -d '{"name":"Acme Bakery"}')"
entity="$(json '["entity_id"]' <<<"$made")" || bad "the owner should be able to start books: $made"
setup="$(web POST /ledger/api/v1/setup -H "X-CSRF-Token: $csrf" -H 'Content-Type: application/json' -d '{"name":"Acme Bakery","country":"AU"}')"
[ "$(web GET /ledger/api/v1/organisation | json '["country"]')" = AU ] || bad "the setup questions should work: $setup"
contact="$(web POST /ledger/api/v1/contacts -H "X-CSRF-Token: $csrf" -H 'Content-Type: application/json' -d '{"name":"Flour Co","kind":"supplier"}')"
[ "$(json '["name"]' <<<"$contact")" = "Flour Co" ] || bad "the owner should be able to add a contact: $contact"
[ "$(code /ledger/api/v1/contacts -X POST -H 'Content-Type: application/json' -d '{"name":"Nope"}')" = 403 ] ||
  bad "a change without the hub's security token should be refused"
[ "$(sql "/data/acme-bakery/ledger/books/$entity/ledgerstudio.db" "SELECT name FROM contacts")" = "Flour Co" ] ||
  bad "the contact should be in the account's own books"
ok "books started, set up and used with the hub's security token, refused without it, kept in the account's folder"
[ "$(code /ledger/api/v1/auth/login -X POST -H "X-CSRF-Token: $csrf" -H 'Content-Type: application/json' -d '{"email":"ada@example.com","password":"x"}')" = 409 ] ||
  bad "LedgerStudio's own login should be switched off behind the hub"
ok "LedgerStudio's own login is switched off: the hub signs people in"
for _ in $(seq 1 45); do
  [ "$(docker inspect -f '{{.State.Health.Status}}' "$container")" = healthy ] && break
  sleep 2
done
[ "$(docker inspect -f '{{.State.Health.Status}}' "$container")" = healthy ] || bad "Docker should see LedgerStudio as healthy"
ok "Docker sees LedgerStudio as healthy behind the hub"
[ "$(web GET /mail/api/v1/auth/status | json '["user"]["user"]["email"]')" = ada@example.com ] ||
  bad "MailStudio should still work beside it"
ok "MailStudio works beside it, with the same sign-in"

echo "keeping out"
web POST /_hub/logout -H "X-CSRF-Token: $csrf" >/dev/null || true
[ "$(code /ledger/ -H 'Accept: text/html')" = 302 ] || bad "signed out, /ledger/ should send the browser to sign in"
ok "signed out, /ledger/ sends the browser to the hub's sign-in"
forged="$(docker run --rm --name t-neighbour --network studioapps "$HUB_IMAGE" python -c "
import urllib.request, urllib.error
r = urllib.request.Request('http://$container:8080/ledger/api/v1/auth/me', headers={
    'X-Studio-Account': 'acme-bakery', 'X-Studio-Account-Id': 'acc_x', 'X-Studio-User': 'usr_x',
    'X-Studio-Email': 'x@x.co', 'X-Studio-Role': 'owner'})
try:
    urllib.request.urlopen(r)
    print('let in')
except urllib.error.HTTPError as e:
    print(e.code)")"
[ "$forged" = 403 ] || bad "another container mustn't be able to pretend to be the gateway: $forged"
ok "another container on the network can't pretend to be the gateway"

echo
echo "All $PASSED checks passed. Clean up with: rm -rf /opt/studioapps (and the containers)"
