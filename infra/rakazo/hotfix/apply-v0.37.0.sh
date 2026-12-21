#!/usr/bin/env bash
# Reapply the Rakazo v0.37.0 bundle hotfixes (upstream PR #9629) to the running
# api and worker containers. Ephemeral: lost whenever either container is recreated.
# Run as root on the Rakazo VPS. Idempotent; safe to rerun.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
API_CONTAINER="${RAKAZO_API_CONTAINER:-rakazo-api-1}"
WORKER_CONTAINER="${RAKAZO_WORKER_CONTAINER:-rakazo-worker-1}"

apply_one() {
  local service="$1" container="$2"
  if ! docker inspect "$container" >/dev/null 2>&1; then
    echo "error: container not found: $container" >&2
    exit 1
  fi
  docker exec -i -u 0 -e P="/app/apps/${service}/dist/index.js" \
    "$container" node < "$SCRIPT_DIR/apply-v0.37.0-bundle.cjs"
}

apply_one api "$API_CONTAINER"
apply_one worker "$WORKER_CONTAINER"

docker restart "$API_CONTAINER" "$WORKER_CONTAINER"
echo "hotfixes applied; api and worker restarted"
