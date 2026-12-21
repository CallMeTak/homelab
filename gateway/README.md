# gateway

Bootstrap stack on the Oracle VPS (callmetak.com public edge):

- `caddy` — the only public listener: 80/443 on the VPS, wildcard DNS-01 via
  Cloudflare token. Attached to `backend` (Authentik) and the external Swarm
  `overlay_network`. No tailnet hop and no unRAID ingress: Caddy is a plain
  container on the VPS (a Swarm manager) and talks to Swarm services over the
  overlay, which itself rides the Tailscale links.
  Image: `homeall/caddy-reverse-proxy-cloudflare` (Caddy + caddy-docker-proxy +
  cloudflare DNS; no custom build). It reads `caddy.*` service labels through
  the `socket-proxy` service (`tecnativa/docker-socket-proxy`, read-only: only
  GET endpoints needed by caddy-docker-proxy, `POST=0`, private `socket`
  network) and merges them with the base `Caddyfile`. Caddy itself no longer
  mounts the Docker socket.
  `Caddyfile` holds global options, snippets, the legacy blocks and the
  wildcard; live services are routed by `deploy.labels` in their compose files.
  Generated config: `docker exec caddy cat /config/caddy/Caddyfile.autosave`
  (or `docker compose cp caddy:/config/caddy/Caddyfile.autosave -`).
- `authentik-server` + `authentik-worker` — IdP (postgres, redis on a private
  `backend` network)
- `core` + `periphery` + `mongo` + MCP bridges (optional override `docker-compose.komodo.yml`) — Komodo UI, tailnet-only
- `komodo-mcp`, `komodo-mcp-ops`, and staged `komodo-secret-mcp` join only the private external network `agent_mcp` (shared with Rakazo `api`/`worker`), never Caddy/public routes; `komodo-mcp-proxy` is an internal Caddy sidecar on `agent_mcp` that rewrites the Host header for komodo-mcp v0.9.0 (`http://komodo-mcp-proxy:3000/mcp` read-only, `:3001` ops)

Deployed by hand from this repo because it contains the deploy tooling itself.
Everything else is deployed through Komodo as Swarm stacks pointing at
`apps/<name>/`.

```
cp .env.example .env && $EDITOR .env
cp komodo.env.example komodo.env && $EDITOR komodo.env
docker compose --env-file .env --env-file komodo.env \
  -f docker-compose.yml -f docker-compose.komodo.yml up -d
```

Requirements on the VPS before first start:

- Docker Swarm is already joined to the homelab Swarm as a **manager** (needed
  for caddy-docker-proxy to see Swarm services), so the external
  `overlay_network` exists and is attachable.
- The external private network `agent_mcp` exists (`docker network create agent_mcp`).
- 80/443 open in the Oracle security list / firewall.

Not yet validated against live services — see `docs/migration.md` for order and rollback.
