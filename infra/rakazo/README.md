# Rakazo deployment

Rakazo runs as plain Docker Compose on the Oracle VPS. Its base compose file
(`docker-compose.images.yml`) comes from the upstream Rakazo release selected
by `RAKAZO_IMAGE_TAG` and is downloaded by Rakazo's `install-images.sh`; we do
not fork that file here.

`docker-compose.override.yml` is the repo-managed local difference: it joins the
Rakazo `api` and `worker` containers to the external private Docker network
`agent_mcp`, where the Komodo MCP bridges live. Caddy has no route to those MCP
containers.

The live `.env` stays on the VPS, untracked.

## One-time VPS setup / apply

Create the shared network once:

```sh
docker network create agent_mcp
```

From the Rakazo deploy directory on the VPS (for example
`/home/ubuntu/rakazo`), install the overlay and recreate the containers so they
join the network:

```sh
cp /path/to/homelab/infra/rakazo/docker-compose.override.yml ./docker-compose.override.yml
docker compose --env-file .env \
  -f docker-compose.images.yml \
  -f docker-compose.override.yml up -d
```

The upstream `install-images.sh` automatically includes
`docker-compose.override.yml` when present in the working directory.

## Verify

```sh
docker network inspect agent_mcp
docker exec rakazo-api-1 getent hosts komodo-mcp komodo-mcp-ops komodo-secret-mcp
docker exec rakazo-worker-1 getent hosts komodo-mcp komodo-mcp-ops komodo-secret-mcp
```

Expected Rakazo MCP server URLs (Rakazo-internal Docker DNS only):

- `http://komodo-mcp:3000/mcp`
- `http://komodo-mcp-ops:3000/mcp`
- `http://komodo-secret-mcp:3000/mcp`
