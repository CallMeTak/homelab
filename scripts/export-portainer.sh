#!/usr/bin/env bash
# Snapshot every Portainer stack (compose file + env) into an export directory.
# Read-only: only GET requests. Output contains secrets — keep it out of Git.
#
# Usage:
#   PORTAINER_URL=https://portainer.<tailnet>.ts.net \
#   PORTAINER_TOKEN=ptr_... \
#   ./scripts/export-portainer.sh ./portainer-export-$(date +%F)
#
# Create the token in Portainer: My account -> API tokens (or a user with
# read access to every environment you need to export).
set -euo pipefail

: "${PORTAINER_URL:?set PORTAINER_URL}"
: "${PORTAINER_TOKEN:?set PORTAINER_TOKEN}"
OUT="${1:?usage: export-portainer.sh <output-dir>}"

API="${PORTAINER_URL%/}/api"
AUTH=(-H "X-API-Key: ${PORTAINER_TOKEN}")

mkdir -p "$OUT"
curl -fsS "${AUTH[@]}" "$API/stacks" > "$OUT/stacks.json"

jq -r '.[] | "\(.Id)\t\(.EndpointId)\t\(.Name)"' "$OUT/stacks.json" |
while IFS=$'\t' read -r id ep name; do
  safe="${name//\//_}"
  dir="$OUT/${ep}-${safe}"
  mkdir -p "$dir"
  curl -fsS "${AUTH[@]}" "$API/stacks/${id}/file" > "$dir/docker-compose.yml"
  # Env vars are NOT in the compose file — Portainer stores them on the stack.
  curl -fsS "${AUTH[@]}" "$API/stacks/${id}" | jq -r '.Env // [] | .[]' > "$dir/portainer.env" || true
  printf 'id=%s endpoint=%s name=%s\n' "$id" "$ep" "$name"
done

echo "exported to $OUT"
echo "reminder: this directory contains secrets; do not commit it."
