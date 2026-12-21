# hermes

| | |
|---|---|
| Deploy | Swarm stack `hermes` via Komodo (repo path `apps/hermes`) |
| Placement | `node.labels.vps == true` — every service runs on the Oracle VPS (ARM64) |
| Public route | `hermes.callmetak.com` -> `hermes-agent:9120` via `caddy.*` labels (Caddy on `overlay_network`) |
| Services | `hermes-agent`, `searxng`, `playwright-service`, `firecrawl`, `rabbitmq`, `nuq-postgres`, `redis` |
| Volumes | `hermes-data` -> `/opt/data`, `hermes-vaults` -> `/opt/vaults`, `firecrawl-postgres-data` -> NuQ Postgres |
| Env | Komodo stack env (see `.env.example`) |
| Owner | Tak |

Images (pinned; all multi-arch amd64/arm64):

- `nousresearch/hermes-agent:v1.0.8` (latest stable as of 2026-12-20)
- `searxng/searxng:2026.12.20-7338ddb46`
- `ghcr.io/firecrawl/firecrawl:2.11.984`, `ghcr.io/firecrawl/playwright-service@sha256:937fd57c…`,
  `ghcr.io/firecrawl/nuq-postgres@sha256:c2e33ff3…` (current upstream self-host stack)
- `rabbitmq:4.4.2-management-alpine`, `redis:8.8-alpine`

## Required Komodo Variables (mark all as secret)

| Variable | Used by | Notes |
|---|---|---|
| `HERMES_OIDC_CLIENT_ID` | hermes-agent | Authentik provider `hermes-web-ui` |
| `HERMES_OIDC_CLIENT_SECRET` | hermes-agent | Authentik provider secret |
| `HERMES_FIRECRAWL_API_KEY` | hermes-agent | passed to Firecrawl requests |
| `HERMES_API_SERVER_KEY` | hermes-agent | bearer key for internal gateway API (`8642`) |
| `HERMES_POSTGRES_PASSWORD` | firecrawl, nuq-postgres | new value; was `pg_pass` in the old file |
| `HERMES_SEARXNG_SECRET` | searxng | random string, e.g. `openssl rand -hex 32` |

The old compose file in chat contained live OIDC/API keys; rotate them in
Authentik / generate fresh values when creating these variables.

## Before first deploy

1. **VPS node label** (one-time, run on a Swarm manager):

   ```sh
   docker node update --label-add vps=true <vps-node>
   ```

   Every service pins to `node.labels.vps == true`; unRAID/RPi/laptop are not
   eligible.

2. **Migrate Hermes state into the new named volumes.** Old state lived at
   `/mnt/user/appdata/hermes-agent/data` and `.../vaults` on unRAID. Swarm named
   volumes are node-local, so copy the old contents to the VPS after the first
   compose create (volumes are created on the VPS because of the placement
   constraint):

   ```sh
   # on unRAID: tar the old dirs to a location the VPS can pull (tailnet)
   tar -C /mnt/user/appdata/hermes-agent -czf hermes-data.tgz data
   tar -C /mnt/user/appdata/hermes-agent -czf hermes-vaults.tgz vaults
   # on the VPS, after the stack exists once (or docker volume create)
   docker run --rm -i -v hermes_hermes-data:/target alpine tar -C /target -xzf - < hermes-data.tgz
   docker run --rm -i -v hermes_hermes-vaults:/target alpine tar -C /target -xzf - < hermes-vaults.tgz
   ```

   Check the actual volume names with `docker volume ls | grep hermes` (Swarm
   stack volumes are prefixed with the stack name, e.g. `hermes_hermes-data`).
   Do not start the stack against an empty data volume if you need the old
   config/keys/sessions — `/opt/data` holds `.env`, `config.yaml`, `sessions/`,
   `memories/`, `skills/`.

3. **Enable the built-in Webapp in `/opt/data/config.yaml`** (on the
   `hermes_hermes-data` volume). The gateway only serves the Webapp when the
   config says so, and Caddy reaches it from another container:

   ```yaml
   webapp:
     enabled: true
     host: 0.0.0.0
     port: 9120
     public_url: "https://hermes.callmetak.com"
   dashboard:
     trusted_proxies:
       - "172.18.0.0/16"   # overlay_network subnet — verify on the VPS:
                           # docker network inspect overlay_network --format '{{range .IPAM.Config}}{{.Subnet}}{{end}}'
   ```

   Auth is unchanged for now (`HERMES_DASHBOARD_AUTH_PROVIDER=oidc` plus the
   existing Authentik issuer/client env vars). Because `public_url` is HTTPS,
   the Authentik provider for `hermes-web-ui` must allow the callback
   `https://hermes.callmetak.com/auth/callback` (the built-in Webapp's path;
   adjust when you are ready to touch auth).

4. **Caddyfile change**: the static `hermes.callmetak.com` block was removed
   from `gateway/Caddyfile`; the site is now generated from the `caddy.*` labels
   on `hermes-agent`. A leftover static block for the same host conflicts with
   the label site, so deploy the stack and reload the gateway Caddy around the
   same time.

## Design notes / changes from the old unRAID compose

- Old placements (unRAID / raspberrypi) replaced by `node.labels.vps == true`
  on all services; `servers` external network and `internal` renamed to the
  private stack network `hermes`; only `hermes-agent` joins `overlay_network`.
- `hermes-webui` (ghcr.io/nesquena/hermes-webui) dropped; Hermes v1.0.8 ships
  the built-in gateway Webapp on `9120` and the legacy dashboard on `9119` is
  deprecated. The old `hermes-agent-src` shared volume is no longer needed
  (`/opt/hermes` is an immutable install tree in the published image).
- API server (`8642`) stays enabled inside the stack for local clients, but is
  no longer routed publicly (the old `/v1/*` handle is gone).
- SearXNG runs from its built-in defaults (`SEARXNG_SECRET` via env; JSON output
  is enabled by default); the old `searxng-settings.yml` bind mount is gone.
- Firecrawl updated to the current upstream layout: service is named
  `firecrawl` (not `api`) with `node dist/src/harness.js --start-docker`, worker
  ports/config folded into the harness, `rabbitmq` 4.x, `redis` 8.x, and
  NuQ Postgres (`nuq-postgres`) kept as the queue backend. `depends_on` and
  `expose`/`ports` removed (Swarm); startup ordering relies on retries.
  The optional FoundationDB services from upstream compose are not included.
- Resource limits sized for the 4 OCPU / 24 GB VPS: firecrawl 4G, playwright 2G,
  nuq-postgres 2G; Hermes/others unlimited for now.
- No `container_name`, `env_file`, `depends_on`, `ports:`, top-level `name:` or
  network/volume `name:` (Swarm rules from `apps/README.md`).

## Deploy steps

1. Create the six Komodo Variables above.
2. Run **Resource Sync** in Komodo against `komodo/stacks.toml`.
3. First deploy: pull the stack, let volumes be created, then restore the old
   data into `hermes_hermes-data` / `hermes_hermes-vaults` (step 2 above) and
   add the `webapp:` block to `config.yaml` (step 3) before starting the
   gateway against real data — or restore first, then deploy.
4. Deploy stack `hermes`, watch `hermes-agent` logs for the gateway on 8642 and
   Webapp on 9120, then confirm `https://hermes.callmetak.com` serves the
   Webapp and Authentik sign-in completes.
5. After the stack is verified, stop the old unRAID Hermes Compose Manager
   project (keep its appdata as backup for a while).
