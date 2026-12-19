# zipline

| | |
|---|---|
| Deploy | Swarm stack `zipline` via Komodo (repo path `apps/zipline`) |
| Swarm services | `postgresql`, `zipline` |
| Caddy upstream | `zipline:3000` on `overlay_network` (hostname in `gateway/Caddyfile`) |
| Placement | `node.labels.storage == true` (unRAID) |
| Ports | none published |
| Volumes | `/mnt/user/appdata/zipline/{db/data,uploads,public,themes}` |
| Env | Komodo stack env (see `.env.example`) |
| Data | `/mnt/user/appdata/zipline` |

Migration notes:

- The old stack lived in Portainer with `stack.env`. Copy every variable from
  Portainer's stack env into the Komodo stack environment. At minimum:
  `POSTGRESQL_USER` (default `zipline`), `POSTGRESQL_PASSWORD`, `POSTGRESQL_DB`
  (default `zipline`), `CORE_SECRET`.
- `zipline` now has an explicit `environment:` block; it no longer receives the
  whole file. Add any `CORE_*` / `FEATURES_*` vars the old stack.env set as
  pass-through lines (`VAR: ${VAR}`).
- `depends_on: service_healthy` is gone. On a fresh database zipline may restart
  once or twice until postgres accepts connections; `restart_policy` handles it.
- Postgres 16, same bind path — existing data is used as-is. `stop-first` update
  config prevents two postgres tasks touching the data directory.
