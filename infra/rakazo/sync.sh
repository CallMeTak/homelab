#!/usr/bin/env bash
# Copy the repo-managed Rakazo Compose files to the VPS deploy directory and
# validate them. Does not touch .env, pull images, or recreate containers.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY_DIR="${RAKAZO_DEPLOY_DIR:-/home/ubuntu/rakazo}"

mkdir -p "$DEPLOY_DIR"
install -m 0644 "$SCRIPT_DIR/docker-compose.images.yml" "$DEPLOY_DIR/docker-compose.images.yml"
install -m 0644 "$SCRIPT_DIR/docker-compose.override.yml" "$DEPLOY_DIR/docker-compose.override.yml"

if [[ ! -f "$DEPLOY_DIR/.env" ]]; then
  echo "warning: $DEPLOY_DIR/.env is missing; copy infra/rakazo/.env.example to it and fill in secrets + required values." >&2
fi

(
  cd "$DEPLOY_DIR"
  docker compose --env-file .env \
    -f docker-compose.images.yml \
    -f docker-compose.override.yml \
    config -q
)
echo "Rakazo Compose files synced to $DEPLOY_DIR and validated."
