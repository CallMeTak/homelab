# immich

| | |
|---|---|
| Deploy | Swarm stack `immich` via Komodo (repo path `apps/immich`) |
| Swarm services | `immich-server`, `immich-machine-learning`, `redis`, `database` |
| Caddy upstream | `immich-server:2283` on `overlay_network` (hostname in `gateway/Caddyfile`) |
| Placement | `node.labels.storage == true` (unRAID) |
| Ports | none published (old `2283:3001` publish removed) |
| Volumes | `${UPLOAD_LOCATION}` (mounted at `/usr/src/app/upload`, legacy container path kept so DB paths stay valid), `/mnt/user/Personal/Family Media` (ro), `${DB_DATA_LOCATION}`, named `model-cache` (node-local, stays on unRAID via placement) |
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
- machine-learning runs CPU-only (no `extends: hwaccel.ml.yml`); add devices
  and the `-openvino`/`-cuda` tag only if you later want acceleration.

Database / VectorChord (Immich 3.0+):

- Immich 3.0 removed support for pgvecto.rs. The old
  `tensorchord/pgvecto-rs:pg14-v0.2.0` image leaves `immich-server` in a restart
  loop with `No vector extension found. Available extensions: vchord, vector`.
- `database` now uses the official Immich dual image
  `ghcr.io/immich-app/postgres:14-vectorchord0.4.3-pgvectors0.2.0` (pg14,
  VectorChord 0.4.3 + pgvecto.rs 0.2.0), pinned by digest. The custom
  `postgres -c ...` command was removed: `shared_preload_libraries`,
  `search_path`, tuning and the database healthcheck are built into the image.
- On first startup Immich rewrites the vectors in VectorChord format. The logs
  can sit at `Reindexing clip_index` / `Reindexing face_index` for a while; let
  it finish. Back up the database first. Do not downgrade Immich below 1.133.0
  after the switch, and do not run the old pgvecto-rs image on the migrated
  data.
- `stop-first` on `database` keeps a redeploy from running two postgres
  containers on the same data dir.
- Immich server and machine-learning are pinned to `v4.0.1` (manifest digest).
  Follow-ups from the v4 migration guide, both optional: upgrade Postgres 14 -> 19 later with
  the `ghcr.io/immich-app/postgres:19-vectorchord1.5.0-upgrade` image (after
  the VectorChord migration above is done), and mount a `/cache` volume in
  `immich-server` (ephemeral data; a named volume stays on unRAID via the
  placement constraint).
