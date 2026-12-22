# Apps (Docker Swarm stacks)

Every public service runs as a Docker Swarm stack, deployed by Komodo against the
Swarm. The public Caddy on the VPS joins the same external `overlay_network`
overlay and proxies to Swarm service names. Nothing publishes a port. Public
hostnames are declared as `caddy.*` labels in each stack's `deploy.labels`
(caddy-docker-proxy on the VPS reads them; the Caddyfile is only for snippets,
legacy blocks and the wildcard).

Swarm rules for every file in `apps/<name>/docker-compose.yml`:

- **No top-level `name:`** (Swarm stack deploy rejects root `name`); the Stack
  name comes from Komodo / `docker stack deploy <name>`.
- **No `name:` on networks or volumes** — the mapping key already names them.
- **No `container_name`** (unsupported by `docker stack deploy`); services are
  reached by their service name on `overlay_network`.
- **No `env_file`** (ignored by `docker stack deploy`). Every variable is either
  literal in `environment:` or interpolated as `${VAR}` and supplied from the
  Komodo stack environment. Keep a `.env.example` listing names only.
- **No `depends_on`** (ignored); `restart_policy` retries tasks until their DB is up.
  On a fresh DB expect a restart cycle or two on first deploy.
- **No `ports:`** on services. Public traffic goes VPS Caddy -> `overlay_network`
  -> service name:container-port. `ports:` in Swarm would publish on every node.
- **Pin stateful services** with `deploy.placement.constraints: [node.labels.storage == true]`
  wherever there is a `/mnt/user/...` bind mount (i.e. everything on unRAID).
  One-time on the Swarm manager:
  `docker node update --label-add storage=true <unraid-node>`
- **Stateful services** use `deploy.update_config.order: stop-first` and a single
  replica so a redeploy never starts a second postgres/redis on the same data dir.
- **Networks**: services that Caddy must reach join external `overlay_network`;
  private per-stack networks (e.g. `zipline`, `immich`) are ordinary stack-scoped
  overlays. `servers` and `br0` are retired.
- Images must support the node architecture (unRAID is x86_64; VPS/RPi/old
  laptop are ARM64) — another reason placement matters. `node.labels.storage == true`
  pins to unRAID only.

## Stacks

| App | Swarm service(s) | Caddy upstream | Env source |
|---|---|---|---|
| `zipline` | `postgresql`, `zipline` | `zipline:3000` (`zipline.callmetak.com`) | Portainer `stack.env` (old) -> Komodo stack env |
| `immich` | `immich-server`, `immich-machine-learning`, `redis`, `database` | `immich-server:2283` (`photos.callmetak.com`) | unRAID Compose Manager `.env` -> Komodo stack env |
| `jellyfin` | `jellyfin` | `jellyfin:8096` (`jellyfin.callmetak.com`) | none (static) |
| `fireshare` | `fireshare` | `fireshare:80` (`v.callmetak.com`) | `ADMIN_PASSWORD`, `DOMAIN`, `SECRET_KEY` |
| `sabnzbd` | `sabnzbd` | `sabnzbd:8080` (`nzb.callmetak.com`) | none (static) |
| `seerr` | `jellyseerr` | `jellyseerr:5055` (`seerr.callmetak.com`) | none (static) |
| `aiostreams` | `aiostreams` | `aiostreams:3000` (`aiostreams.callmetak.com`) | Komodo stack env (`SECRET_KEY`, `AIOSTREAMS_AUTH`, `ADDON_PASSWORD`, `EWEKA_*`, `TMDB_*`, `TVDB_API_KEY`) |
| `n8n` | `n8n`, `task-runners`, `redis` | `n8n:5678` (`n8n.callmetak.com`) | Komodo stack env (`N8N_RUNNERS_AUTH_TOKEN`) |
| `hermes` | `hermes-agent`, `searxng`, `firecrawl`, `playwright-service`, `rabbitmq`, `nuq-postgres`, `redis` | `hermes-agent:9120` (`hermes.callmetak.com`) | Komodo stack env (`HERMES_WEBAPP_*`, `HERMES_FIRECRAWL_API_KEY`, `HERMES_API_SERVER_KEY`, `HERMES_POSTGRES_PASSWORD`, `HERMES_SEARXNG_SECRET`) |
| `homepage` | `homepage` | `homepage:3000` (`home.callmetak.com`) | Komodo stack env (`HOMEPAGE_AUTH_SECRET`, `HOMEPAGE_AUTH_PASSWORD`; both secret) |
| `jazzy` | `jazzy` | `jazzy:80` (`jazzy.callmetak.com`) | none (static; optional `TZ`) |
| `pixieset-mcp` | `pixieset-mcp` | `pixieset-mcp:3000` (`pixieset-mcp.callmetak.com`) | Komodo stack env (`PIXIESET_MCP_IMAGE`, `MCP_OAUTH_CLIENT_ID`, `MCP_OAUTH_CLIENT_SECRET`, `MCP_OAUTH_APPROVAL_PASSWORD`, `PIXIESET_STUDIO_COOKIE`, `PIXIESET_GALLERY_COOKIE`, `PIXIESET_CSRF_TOKEN`) |

Authentik is no longer here — it is part of `gateway/` on the VPS. `adguardhome`
is not converted: it is a host-network/DNS service; keep it plain Docker on the
RPi (or scrap it) — never on the Swarm.

## Notes

Paths like `/mnt/user/` live on unRAID. Named volumes in Swarm are node-local;
with `storage == true` placement they stay on unRAID.
