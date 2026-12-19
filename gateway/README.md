# gateway

Bootstrap stack on the Oracle VPS (callmetak.com public edge):

- `caddy` — reverse proxy, wildcard DNS-01 via Cloudflare token, `edge` network
- `authentik-server` + `authentik-worker` — IdP (postgres, redis on a private `backend` network)
- `core` + `periphery` + `mongo` (optional override `docker-compose.komodo.yml`) — Komodo UI, tailnet-only

Deployed by hand from this repo because it contains the deploy tooling itself.
Everything else is deployed through Komodo as stacks pointing at `apps/<name>/`.

```
cp .env.example .env && $EDITOR .env
cp komodo.env.example komodo.env && $EDITOR komodo.env
docker compose --env-file .env --env-file komodo.env \
  -f docker-compose.yml -f docker-compose.komodo.yml up -d
```

Not yet validated against live services — see `docs/migration.md` for order and rollback.
