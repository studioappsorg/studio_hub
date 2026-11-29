#!/usr/bin/env bash
# StudioHub bootstrap: turns a fresh Ubuntu or Debian server into a Studio Apps server.
#
#   curl -fsSL https://get.getstudioapps.com/bootstrap.sh | sudo bash
#
# It installs Docker, the server's shared Caddy (the `studioapps` command, from studio-edge)
# and StudioHub, and prints the one-time setup code. Everything else (your address, your
# account, your apps) happens in the browser. Other Studio apps can share the server: each
# one adds its own site to the same Caddy.
#
# Options:
#   --dir DIR           where StudioHub lives (default /opt/studioapps/studiohub)
#   --image IMAGE       the StudioHub image (default: the current release, pinned by digest)
#   --registry PREFIX   where app images may come from (default ghcr.io/studioappsorg/)
#   --catalog-url URL   the app catalog to offer (default: the Studio Apps catalog)
#   --email ADDRESS     for Let's Encrypt's certificate notices (optional)
#   --edge-script PATH  use this copy of edge.sh instead of downloading it (it's still checked)
#   --dry-run           show what would happen and write the files, but change nothing else
set -euo pipefail

DIR=/opt/studioapps/studiohub
IMAGE="${STUDIOHUB_IMAGE:-ghcr.io/studioappsorg/studiohub@sha256:0000000000000000000000000000000000000000000000000000000000000000}"
REGISTRY="ghcr.io/studioappsorg/"
CATALOG_URL="https://getstudioapps.com/catalog.json"
EMAIL=""
EDGE_SCRIPT=""
DRY_RUN=0

# The shared Caddy's script this release was tested with. Never a newer one by surprise.
EDGE_VERSION="0.1.0"
EDGE_SHA256="e52391e30d05f40ff1c0c42074e36c4658f9892d0be76277d058d7a6cb066bef"
EDGE_URL="https://getstudioapps.com/edge/edge-${EDGE_VERSION}.sh"
EDGE_DIR="${STUDIOAPPS_EDGE_DIR:-/opt/studioapps/edge}"
STUDIOAPPS=/usr/local/bin/studioapps

while [ $# -gt 0 ]; do
  case "$1" in
    --dir) DIR="$2"; shift 2 ;;
    --image) IMAGE="$2"; shift 2 ;;
    --registry) REGISTRY="$2"; shift 2 ;;
    --catalog-url) CATALOG_URL="$2"; shift 2 ;;
    --email) EMAIL="$2"; shift 2 ;;
    --edge-script) EDGE_SCRIPT="$2"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done

say() { printf '\033[1m==>\033[0m %s\n' "$*"; }
fail() { printf '\033[31mStopped:\033[0m %s\n' "$*" >&2; exit 1; }
run() {
  if [ "$DRY_RUN" = 1 ]; then printf '    (dry run) %s\n' "$*"; else "$@"; fi
}

# ---------------------------------------------------------------------------- checks

if [ "$DRY_RUN" = 0 ]; then
  [ "$(id -u)" = 0 ] || fail "Run this as root (sudo bash)."
  [ -r /etc/os-release ] || fail "This needs Ubuntu or Debian."
  # shellcheck disable=SC1091
  . /etc/os-release
  case "${ID:-}" in ubuntu|debian) ;; *) fail "This needs Ubuntu or Debian, not ${ID:-unknown}." ;; esac
  if [ -e "$DIR/compose.yml" ]; then
    fail "$DIR already has a StudioHub install. To start again, remove $DIR first."
  fi
fi

# ---------------------------------------------------------------------------- Docker

if command -v docker >/dev/null 2>&1; then
  say "Docker is already installed"
else
  say "Installing Docker"
  run sh -c "curl -fsSL https://get.docker.com | sh"
fi

# ---------------------------------------------------------------------------- the shared Caddy

# Keep an installed `studioapps` if it's this version or newer (another app may have put it there).
edge_current() {
  [ -x "$STUDIOAPPS" ] || return 1
  local have
  have="$("$STUDIOAPPS" version 2>/dev/null || true)"
  [ -n "$have" ] && [ "$(printf '%s\n%s\n' "$EDGE_VERSION" "$have" | sort -V | head -n 1)" = "$EDGE_VERSION" ]
}

if edge_current; then
  say "The studioapps command is already installed ($("$STUDIOAPPS" version))"
else
  say "Installing the studioapps command (shared Caddy, $EDGE_VERSION)"
  fetched="$(mktemp)"
  trap 'rm -f "$fetched"' EXIT
  if [ -n "$EDGE_SCRIPT" ]; then
    cp "$EDGE_SCRIPT" "$fetched"
  elif [ "$DRY_RUN" = 0 ]; then
    curl -fsSL --max-time 30 "$EDGE_URL" -o "$fetched" || fail "Couldn't download $EDGE_URL"
  fi
  if [ "$DRY_RUN" = 0 ]; then
    echo "$EDGE_SHA256  $fetched" | sha256sum -c --quiet - >/dev/null 2>&1 ||
      fail "The shared Caddy's script doesn't match the one this installer was tested with, so it wasn't used."
    install -m 0755 "$fetched" "$STUDIOAPPS"
  else
    printf '    (dry run) install %s as %s\n' "${EDGE_SCRIPT:-$EDGE_URL}" "$STUDIOAPPS"
  fi
fi

say "Starting the shared Caddy"
if [ -n "$EMAIL" ]; then
  run "$STUDIOAPPS" edge ensure --email "$EMAIL"
else
  run "$STUDIOAPPS" edge ensure
fi

# ---------------------------------------------------------------------------- files

PUBLIC_IP="${STUDIOHUB_PUBLIC_IP:-}"
if [ -z "$PUBLIC_IP" ] && [ "$DRY_RUN" = 0 ]; then
  PUBLIC_IP="$(curl -fsS --max-time 10 https://api.ipify.org || true)"
fi
# Until a domain is chosen the hub answers on the server's IP address, or on any
# address over plain HTTP when the IP couldn't be found.
if [ -n "$PUBLIC_IP" ]; then SITE="http://$PUBLIC_IP"; OPEN="http://$PUBLIC_IP/"; else SITE=":80"; OPEN="http://<this server's IP>/"; fi

say "Writing $DIR"
mkdir -p "$DIR/data/_hub"
chmod 700 "$DIR/data/_hub"

if [ "$DRY_RUN" = 0 ]; then
  curl -fsSL --max-time 30 "$CATALOG_URL" -o "$DIR/data/_hub/catalog.json" || echo "[]" > "$DIR/data/_hub/catalog.json"
else
  echo "[]" > "$DIR/data/_hub/catalog.json"
fi

cat > "$DIR/compose.yml" <<COMPOSE
# Written by StudioHub's bootstrap. StudioHub manages the apps; you shouldn't need to edit this.
name: studiohub

networks:
  # The shared Caddy's network (studio-edge): Caddy at 172.31.250.2, the hub and every app.
  studioapps:
    external: true

services:
  hub:
    image: ${IMAGE}
    restart: unless-stopped
    volumes:
      - ./data:/data
      - /var/run/docker.sock:/var/run/docker.sock
      # The hub keeps its own site file here, studiohub.caddy, and nothing else.
      - ${EDGE_DIR}/sites:/edge/sites
    environment:
      STUDIOHUB_BASE_URL: ${SITE/#:80/http://localhost}
      STUDIOHUB_PUBLIC_IP: ${PUBLIC_IP}
      STUDIOHUB_REQUIRE_SETUP_TOKEN: "1"
      STUDIOHUB_SELF_RESTART: "1"
      STUDIOHUB_EDGE_SITES: /edge/sites
      STUDIOHUB_HOST_EDGE_SITES: ${EDGE_DIR}/sites
      STUDIOHUB_EDGE_CONTAINER: studioapps-edge
      STUDIOHUB_CADDY_SITE: "${SITE}"
      STUDIOHUB_HUB_UPSTREAM: studiohub-app:8090
      STUDIOHUB_APP_HUB_URL: http://studiohub-app:8090
      STUDIOHUB_GATEWAY_IP: 172.31.250.2
      STUDIOHUB_DOCKER_NETWORK: studioapps
      STUDIOHUB_HOST_DATA_DIR: ${DIR}/data
      STUDIOHUB_REGISTRY: ${REGISTRY}
      STUDIOHUB_CATALOG: /data/_hub/catalog.json
      # Fetched again every few hours, and when an owner checks for new versions.
      STUDIOHUB_CATALOG_URL: ${CATALOG_URL}
      # Only the shared Caddy may say who the visitor is (X-Forwarded-For).
      STUDIOHUB_TRUSTED_PROXIES: 172.31.250.2
    command: ["studiohub", "serve", "--host", "0.0.0.0", "--port", "8090"]
    networks:
      studioapps:
        aliases: [studiohub-app]
COMPOSE

# The hub's first site file. From now on the hub rewrites it itself as apps come and go.
SITE_FILE="$DIR/studiohub.caddy"
cat > "$SITE_FILE" <<CADDY
# Written by StudioHub, which rewrites it whenever its apps change. Don't edit it here.
${SITE} {
	import studio studiohub
	reverse_proxy studiohub-app:8090
}
CADDY

# ---------------------------------------------------------------------------- start

say "Starting StudioHub"
run docker compose --project-directory "$DIR" -f "$DIR/compose.yml" up -d --quiet-pull
run "$STUDIOAPPS" site add studiohub --file "$SITE_FILE"
rm -f "$SITE_FILE"

CODE_FILE="$DIR/data/_hub/setup-token"
if [ "$DRY_RUN" = 0 ]; then
  for _ in $(seq 1 60); do
    [ -s "$CODE_FILE" ] && break
    sleep 2
  done
  [ -s "$CODE_FILE" ] || fail "StudioHub didn't start. See: docker compose -f $DIR/compose.yml logs hub"
  CODE="$(cat "$CODE_FILE")"
else
  CODE="abc123-def456-789abc-def012"
fi
printf '%s\n' "$CODE" > "$DIR/setup-code"
chmod 600 "$DIR/setup-code"

BANNER="
  Studio Apps is ready to set up.

    Open:        ${OPEN}
    Setup code:  ${CODE}

  The code works once. It's also in ${DIR}/setup-code.
  See what the server's shared Caddy serves with: studioapps sites
"
printf '%s\n' "$BANNER"
if [ "$DRY_RUN" = 0 ]; then
  printf '%s\n' "$BANNER" > /etc/motd
fi
