#!/usr/bin/env bash
# The whole server, for real: bootstrap.sh installs the shared Caddy and StudioHub, another
# Studio app shares the Caddy, and an app behind StudioHub is reached through its sign-in.
#
# It takes over ports 80 and 443, /opt/studioapps and the studioapps network, so run it on a
# throwaway VM, never on a server in use:
#
#   sudo install/server-test.sh --image studiohub:test [--edge-script ../studio-edge/edge.sh] [--app-first]
#
# --app-first installs another app on the shared Caddy before StudioHub, the other order.
#
# Build the image first, from the repository root: docker build -f server/Dockerfile -t studiohub:test .
# The Caddy image (caddy:2.10) must be available to Docker. Also needs curl and python3.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
IMAGE=""
EDGE_SCRIPT=""
APP_FIRST=0
while [ $# -gt 0 ]; do
  case "$1" in
    --image) IMAGE="$2"; shift 2 ;;
    --edge-script) EDGE_SCRIPT="$2"; shift 2 ;;
    --app-first) APP_FIRST=1; shift ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done
[ -n "$IMAGE" ] || { echo "Usage: $0 --image IMAGE [--edge-script PATH]" >&2; exit 2; }
[ "$(id -u)" = 0 ] || { echo "Run this as root." >&2; exit 1; }

HUB_DIR=/opt/studioapps/studiohub
HOST=127.0.0.1
JAR="$(mktemp)"
PASSED=0

ok() { PASSED=$((PASSED + 1)); printf '  \033[32mok\033[0m %s\n' "$*"; }
bad() { printf '  \033[31mFAILED\033[0m %s\n' "$*" >&2; exit 1; }
hub() { docker compose --project-directory "$HUB_DIR" -f "$HUB_DIR/compose.yml" "$@"; }
json() { python3 -c "import json,sys; print(json.load(sys.stdin)$1)"; }
# A request through the shared Caddy, as a browser at the server's IP address would make it.
web() { local method="$1" path="$2"; shift 2; curl -s -b "$JAR" -c "$JAR" -X "$method" "http://$HOST$path" "$@"; }
sql() { hub exec -T hub python -c "import sqlite3; print(sqlite3.connect('/data/_hub/hub.db').execute(\"$1\").fetchone()[0])"; }

clean() {
  docker rm -f t-astro t-echo t-neighbour >/dev/null 2>&1 || true
  [ -f "$HUB_DIR/compose.yml" ] && hub down -v >/dev/null 2>&1 || true
  docker rm -f studioapps-edge >/dev/null 2>&1 || true
  docker network rm studioapps >/dev/null 2>&1 || true
  rm -rf /opt/studioapps
}
trap 'rm -f "$JAR"' EXIT
clean

other_app() {
  docker run -d --name t-astro --network studioapps --network-alias astrologystudio-app caddy:2.10 \
    caddy respond --listen :8080 "astrology" >/dev/null
  printf 'http://astro.test {\n\timport studio astrologystudio\n\treverse_proxy astrologystudio-app:8080\n}\n' >/tmp/astro.caddy
  studioapps site add astrologystudio --file /tmp/astro.caddy >/dev/null
}

if [ "$APP_FIRST" = 1 ]; then
  echo "another Studio app first"
  install -m 0755 "${EDGE_SCRIPT:-/dev/null}" /usr/local/bin/studioapps
  studioapps edge ensure >/dev/null
  other_app
  [ "$(curl -s -H 'Host: astro.test' "http://$HOST/")" = astrology ] || bad "astro.test should answer"
  ok "another app is already on the shared Caddy"
fi

echo "bootstrap"
args=(--image "$IMAGE")
[ -n "$EDGE_SCRIPT" ] && args+=(--edge-script "$EDGE_SCRIPT")
out="$(STUDIOHUB_PUBLIC_IP=$HOST bash "$ROOT/install/bootstrap.sh" "${args[@]}" 2>&1)" || bad "bootstrap failed: $out"
code="$(sed -n 's/^ *Setup code: *//p' <<<"$out")"
[ -n "$code" ] && [ "$code" = "$(cat "$HUB_DIR/setup-code")" ] || bad "no setup code in: $out"
ok "bootstrap.sh installs the shared Caddy and StudioHub and prints the setup code"
[ "$(stat -c %a "$HUB_DIR/data/_hub")" = 700 ] || bad "_hub should be 0700"
[ -f /opt/studioapps/edge/sites/studiohub.caddy ] || bad "the hub's site file should be in the shared Caddy"
studioapps sites | grep -E -q "^studiohub +http://$HOST +studiohub-app:8090 +200" || bad "studioapps sites: $(studioapps sites)"
ok "StudioHub is a site in the shared Caddy, at the server's IP address, and answers"
[ "$(web GET /_hub/health | json '["status"]')" = ok ] || bad "the hub should answer through the shared Caddy"
ok "the hub answers through the shared Caddy"

echo "another Studio app on the same server"
[ "$APP_FIRST" = 1 ] || other_app
[ "$(curl -s -H 'Host: astro.test' "http://$HOST/")" = astrology ] || bad "astro.test should reach the other app"
[ "$(web GET /_hub/health | json '["status"]')" = ok ] || bad "the hub should still answer"
ok "another app's site and the hub share the Caddy"

echo "setup and an app behind StudioHub"
web POST /_hub/setup -H 'Content-Type: application/json' \
  -d "{\"token\":\"$code\",\"business_name\":\"Acme Bakery\",\"username\":\"acme-bakery\",\"name\":\"Ada Owner\",\"email\":\"ada@example.com\",\"password\":\"correct horse battery\"}" \
  | json '["user"]["email"]' | grep -q ada@example.com || bad "setup should create the owner"
ok "the setup code makes the owner account"
docker run -d --name t-echo --network studioapps -v "$ROOT/tools:/tools:ro" "$IMAGE" \
  python /tools/echo_app.py --host 0.0.0.0 --port 9009 >/dev/null
docker cp "$ROOT/tools/echo.manifest.json" "$(hub ps -q hub)":/tmp/echo.manifest.json
hub exec -T hub studiohub register-app --manifest /tmp/echo.manifest.json --upstream http://t-echo:9009 --all >/dev/null
hub exec -T hub studiohub reload-routes >/dev/null
for _ in $(seq 1 30); do grep -q "handle /echo/\*" /opt/studioapps/edge/sites/studiohub.caddy && break; sleep 1; done
grep -q "handle /echo/\*" /opt/studioapps/edge/sites/studiohub.caddy || bad "the hub should add /echo/ to its site file"
ok "the hub rewrites its own site file in the shared Caddy (validated, then reloaded)"
[ "$(curl -s -H 'Host: astro.test' "http://$HOST/")" = astrology ] || bad "the other app should be untouched"
ok "the other app carries on while the hub changes its site"

csrf="$(web GET /_hub/session | json '["csrf_token"]')"
me="$(web GET /_hub/session | json '["user"]["id"]')"
web PUT "/_hub/users/$me/apps/echo" -H "X-CSRF-Token: $csrf" -H 'Content-Type: application/json' -d '{"role":"owner"}' >/dev/null
seen="$(web GET /echo/hello -H 'X-Studio-Role: admin')"
[ "$(json '["studio"]["X-Studio-Role"]' <<<"$seen")" = owner ] || bad "echo should see the hub's role, not the browser's: $seen"
[ "$(json '["studio"]["X-Studio-Email"]' <<<"$seen")" = ada@example.com ] || bad "echo should see who's signed in"
ok "an app behind the hub gets X-Studio-* from the hub only, through the shared Caddy"
curl -s -o /dev/null -w '%{http_code}' "http://$HOST/echo/hello" | grep -q 401 || bad "signed out should be refused"
ok "signed out, the app isn't reachable"

echo "forwarded addresses"
web POST /_hub/logout -H "X-CSRF-Token: $csrf" >/dev/null || true
web POST /_hub/login -H 'Content-Type: application/json' -H 'X-Forwarded-For: 198.51.100.7' \
  -d '{"email":"ada@example.com","password":"correct horse battery"}' >/dev/null
latest="$(sql "SELECT ip FROM sessions ORDER BY created_at DESC LIMIT 1")"
[ "$latest" != 198.51.100.7 ] && [ -n "$latest" ] || bad "a browser's X-Forwarded-For should be replaced by Caddy: $latest"
ok "a browser can't set its own address through the shared Caddy ($latest)"
docker run --rm --name t-neighbour --network studioapps "$IMAGE" python -c "
import json, urllib.request
r = urllib.request.Request('http://studiohub-app:8090/_hub/login', method='POST',
    data=json.dumps({'email': 'ada@example.com', 'password': 'correct horse battery'}).encode(),
    headers={'Content-Type': 'application/json', 'X-Forwarded-For': '198.51.100.8'})
urllib.request.urlopen(r).read()"
latest="$(sql "SELECT ip FROM sessions ORDER BY created_at DESC LIMIT 1")"
[ "$latest" != 198.51.100.8 ] || bad "another container mustn't be able to fake its address"
[[ "$latest" == 172.31.250.* ]] && [ "$latest" != 172.31.250.2 ] || bad "the neighbour's real address should be recorded: $latest"
ok "another container on the network can't fake its address: the hub trusts only 172.31.250.2 ($latest)"

echo "removing the other app"
studioapps site remove astrologystudio >/dev/null
[ "$(web GET /_hub/health | json '["status"]')" = ok ] || bad "the hub should carry on"
ok "removing another app's site leaves the hub running"

echo
echo "All $PASSED server checks passed. Clean up with: docker rm -f t-astro t-echo; rm -rf /opt/studioapps (and the containers)"
