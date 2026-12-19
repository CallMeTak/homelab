# gateway

Bootstrap stack on the Oracle VPS (callmetak.com public edge):

- `caddy` — the only public listener: 80/443 on the VPS, wildcard DNS-01 via
  Cloudflare token. Attached to `backend` (Authentik) and the external Swarm
  `overlay_network` (all Swarm service names: `zipline`, `immich-server`,
  `jellyfin`, ...). No tailnet hop and no unRAID ingress: Caddy is a plain
  container on a Swarm node and talks to Swarm services over the overlay, which
  itself rides the Tailscale links.
- `authentik-server` + `authentik-worker` — IdP (postgres, redis on a private
  `backend` network)
- `core` + `periphery` + `mongo` (optional override `docker-compose.komodo.yml`) — Komodo UI, tailnet-only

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

- Docker Swarm is already joined to the homelab Swarm (the VPS is a Swarm node),
  so the external `overlay_network` exists and is attachable.
- 80/443 open in the Oracle security list / firewall.

Not yet validated against live services — see `docs/migration.md` for order and rollback.
