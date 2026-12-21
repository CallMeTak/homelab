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
| `HERMES_FIRECRAWL_API_KEY` | hermes-agent | passed to Firecrawl requests |
| `HERMES_API_SERVER_KEY` | hermes-agent | bearer key for internal gateway API (`8642`) |
| `HERMES_POSTGRES_PASSWORD` | firecrawl, nuq-postgres | random password |
| `HERMES_SEARXNG_SECRET` | searxng | random string, e.g. `openssl rand -hex 32` |
| `HERMES_WEBAPP_PASSWORD` | hermes-agent | temporary Webapp sign-in password (`dashboard.basic_auth.password`) |
| `HERMES_WEBAPP_AUTH_SECRET` | hermes-agent | session-token signing key, 32+ random bytes (`dashboard.basic_auth.secret`) |

`HERMES_WEBAPP_USERNAME` (stack env literal, default `tak`) is not a secret.

The old compose file in chat contained live keys; none were reused — every
secret above was generated fresh with the Komodo Secret Writer.

Webapp sign-in is a **temporary username/password gate** (`basic` provider,
`HERMES_DASHBOARD_BASIC_AUTH_*`) so the built-in Webapp can start on `0.0.0.0`
without waiting for Authentik. The Hermes docs discourage `basic` on a public
host; switch to Authentik OIDC when ready (replace the three
`HERMES_DASHBOARD_BASIC_AUTH_*` env vars with `HERMES_DASHBOARD_AUTH_PROVIDER=oidc`,
`HERMES_DASHBOARD_OIDC_ISSUER`, `HERMES_DASHBOARD_OIDC_CLIENT_ID`,
`HERMES_DASHBOARD_OIDC_CLIENT_SECRET` and a provider callback
`https://hermes.callmetak.com/auth/callback`).

## Before first deploy

1. **VPS node label** (already added by Tak): every service pins to
   `node.labels.vps == true`; unRAID/RPi/laptop are not eligible. On a Swarm
   manager: `docker node update --label-add vps=true <vps-node>`.

2. **Webapp config from the repo** (`apps/hermes/config.yaml`, mounted
   read-only at `/etc/hermes/config.yaml` via compose `configs:`). Hermes merges
   this managed overlay over `/opt/data/config.yaml`, so nothing has to be
   written into the volume by hand. It sets:

   ```yaml
   webapp:
     enabled: true
     host: 0.0.0.0
     port: 9120
     public_url: "https://hermes.callmetak.com"
   dashboard:
     trusted_proxies:
       - "10.0.1.0/24"
   ```

   `trusted_proxies` is the `overlay_network` subnet (from the VPS:
   `docker network inspect overlay_network --format '{{range .IPAM.Config}}{{.Subnet}}{{end}}'`)
   — the only non-loopback source whose `X-Forwarded-Proto` / `X-Forwarded-For`
   headers Hermes trusts, so sign-in cookies get `Secure` and Hermes builds
   `https://` callbacks. Hermes rejects `*`, `0.0.0.0/0` and `::/0`.

   The compose `configs:` entry is named `webapp_config_v1` (Swarm object
   `hermes_webapp_config_v1`). Swarm configs are immutable: if `config.yaml`
   content changes later, bump the name in `docker-compose.yml`
   (`webapp_config_v2`), otherwise `docker stack deploy` keeps the old content.
   `file_paths` in `komodo/stacks.toml` lists only `docker-compose.yml`:
   Komodo passes those paths to `docker stack deploy -f ...`, so every entry
   must be a compose file. `config.yaml` is fetched by the normal repo clone
   and read through the compose `configs:` entry (`./config.yaml`).

3. **Caddyfile change**: the static `hermes.callmetak.com` block was removed
   from `gateway/Caddyfile`; the site is generated from the `caddy.*` labels on
   `hermes-agent`. Deploy the stack and reload the gateway Caddy around the
   same time so the label site takes over.

No migration of the old unRAID instance: the stack starts with fresh named
volumes. On first start open `https://hermes.callmetak.com` and sign in with
the `HERMES_WEBAPP_USERNAME` / `HERMES_WEBAPP_PASSWORD` pair.

## Design notes / changes from the old unRAID compose

- Old placements (unRAID / raspberrypi) replaced by `node.labels.vps == true`
  on all services; `servers` external network and `internal` renamed to the
  private stack network `hermes`; only `hermes-agent` joins `overlay_network`.
- `hermes-webui` (ghcr.io/nesquena/hermes-webui) dropped; Hermes v1.0.8 ships
  the built-in gateway Webapp on `9120` and the legacy dashboard on `9119` is
  deprecated and not enabled (`HERMES_DASHBOARD*` env removed). Webapp sign-in
  is the temporary `basic` username/password provider. The old
  `hermes-agent-src` shared volume is no longer needed (`/opt/hermes` is an
  immutable install tree in the published image).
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

1. All six Komodo Variables above were created with the Secret Writer
   (`HERMES_WEBAPP_PASSWORD`, `HERMES_WEBAPP_AUTH_SECRET`,
   `HERMES_FIRECRAWL_API_KEY`, `HERMES_API_SERVER_KEY`,
   `HERMES_POSTGRES_PASSWORD`, `HERMES_SEARXNG_SECRET`).
2. Run **Resource Sync** in Komodo against `komodo/stacks.toml`.
3. Deploy stack `hermes`; watch `hermes-agent` logs for the gateway on 8642 and
   the Webapp on 9120, then confirm `https://hermes.callmetak.com` serves the
   Webapp and the username/password sign-in completes.
