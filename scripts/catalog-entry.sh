#!/usr/bin/env bash
# Prints an app's catalog entry for a released image, pinned by its digest:
#
#   scripts/catalog-entry.sh ghcr.io/studioappsorg/mailstudio:0.9.1
#
# Paste the "image" line into catalog/catalog.json (or the whole entry, for a new app), then
# publish the file at the hub's catalog address (STUDIOHUB_CATALOG_URL). Needs Docker with
# buildx, and read access to the image.
set -euo pipefail
ref="${1:?Usage: scripts/catalog-entry.sh REGISTRY/NAME:VERSION}"
case "$ref" in *@*) echo "Give a tag (name:version), not a digest." >&2; exit 2 ;; esac
name="${ref%:*}"
version="${ref##*:}"
digest="$(docker buildx imagetools inspect "$ref" --format '{{json .Manifest}}' | python3 -c 'import json, sys; print(json.load(sys.stdin)["digest"])')"
[[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] || { echo "Unexpected digest: $digest" >&2; exit 1; }
python3 - "$name@$digest" "$version" <<'PY'
import json, sys
image, version = sys.argv[1], sys.argv[2]
print(json.dumps({"version": version, "image": image}, indent=2))
PY
