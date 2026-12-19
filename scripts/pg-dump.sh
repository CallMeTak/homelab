#!/usr/bin/env bash
# Nightly Authentik database dump, run on the VPS from the repo root.
# Writes gateway/backups/authentik-<date>.sql.gz (gitignored).
set -euo pipefail

cd "$(dirname "$0")/.."
set -a; . gateway/.env; set +a

OUT_DIR="gateway/backups"
mkdir -p "$OUT_DIR"
OUT="$OUT_DIR/authentik-$(date +%F).sql.gz"

docker compose -f gateway/docker-compose.yml exec -T postgres \
  pg_dump -U "${AUTHENTIK_DB_USER:-authentik}" "${AUTHENTIK_DB_NAME:-authentik}" |
  gzip > "$OUT"

echo "wrote $OUT"
# Next step (not automated yet): push to unRAID via restic/rsync.
