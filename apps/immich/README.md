# immich

| | |
|---|---|
| Deploy | Swarm stack `immich` via Komodo (repo path `apps/immich`) |
| Swarm services | `immich-server`, `immich-machine-learning`, `redis`, `database` |
| Caddy upstream | `immich-server:2283` on `overlay_network` (hostname in `gateway/Caddyfile`) |
| Placement | `node.labels.storage == true` (unRAID) |
| Ports | none published (old `2283:3001` publish removed) |
| Volumes | `${UPLOAD_LOCATION}`, `/mnt/user/Personal/Family Media` (ro), `${DB_DATA_LOCATION}`, named `model-cache` (node-local, stays on unRAID via placement) |
| Env | Komodo stack env (see `.env.example`) |
| Data | `UPLOAD_LOCATION` and `DB_DATA_LOCATION` on unRAID |

Migration notes:

- The old deployment was an unRAID Compose Manager project (not Portainer)
  with a `.env` beside the compose file. Copy `IMMICH_VERSION`, `UPLOAD_LOCATION`,
  `DB_DATA_LOCATION`, `DB_USERNAME`, `DB_PASSWORD`, `DB_DATABASE_NAME`, `TZ`
  from that `.env` into the Komodo stack environment. Do not change
  `UPLOAD_LOCATION`/`DB_DATA_LOCATION` paths.
- `env_file: .env` is not supported by Swarm stacks; `immich-server` now gets the
  DB/Redis/ML connection variables explicitly. If the old `.env` set other
  variables the containers relied on (e.g. `MACHINE_LEARNING_*`, `IMMICH_*`
  tuning), add them under `environment:` as pass-throughs.
- `ports: 2283:3001` removed. The Caddyfile gets
  `immich.callmetak.com -> reverse_proxy immich-server:2283`.
- `depends_on` removed; on first start `immich-server` may restart until
  postgres and redis are accepting connections (restart policy retries).
- Same postgres image pinned by digest (pgvecto-rs pg14) and existing bind
  mounts, so the existing library and database are used as-is. `stop-first`
  keeps a redeploy from running two databases on the same data dir.
- machine-learning runs CPU-only (no `extends: hwaccel.ml.yml`); add devices
  and the `-openvino`/`-cuda` tag only if you later want acceleration.
