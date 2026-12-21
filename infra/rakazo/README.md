# Rakazo deployment

Rakazo runs as plain Docker Compose on the Oracle VPS, deployed from
`/home/ubuntu/rakazo`. This directory is the repo-managed source of truth for
its Compose configuration. The live `.env`, persistent data, and running
containers stay on the VPS and are not tracked.

## Files

| File | Purpose |
| --- | --- |
| `docker-compose.images.yml` | Pinned copy of upstream Rakazo's base Compose file, vendored from `elie222/rakazo` **v0.37.0** (`infra/compose/docker-compose.images.yml`, commit `fdf04b3`) on 2026-12-20. No service-definition changes. |
| `docker-compose.override.yml` | Repo-managed local overlay: joins Rakazo `api` and `worker` to the external private Docker network `agent_mcp` where the Komodo MCP bridges run. No MCP port is published by Caddy. |
| `.env.example` | Non-secret template vendored from upstream v0.37.0. Local changes: image tags pinned to `v0.37.0` and `MCP_ALLOW_PRIVATE_ENDPOINT=true` enabled for the internal MCP endpoints. |
| `sync.sh` | Copies both Compose files to `/home/ubuntu/rakazo` (or `$RAKAZO_DEPLOY_DIR`) and runs `docker compose config -q`. Never touches `.env` or recreates containers. |
| `hotfix/` | Temporary reapplication script for the two Rakazo v0.37.0 bundle fixes (upstream PR #9629). Ephemeral and only needed until a released image includes the fixes. |

Not tracked in Git: `/home/ubuntu/rakazo/.env` (secrets plus host settings),
persistent data, the actual container filesystems, and the hot-patched bundles.
The real `.env` is created from `.env.example` on the host and kept `chmod 600`.
Never overwrite an existing `.env` during a sync.

`MCP_ALLOW_PRIVATE_ENDPOINT=true` is required because Rakazo's API and worker
call the MCP bridges over the private `agent_mcp` network. It is a
deployment-wide escape hatch; keep it off on a public multi-user install.

## Current pinned version

- Upstream base: **v0.37.0** (`fdf04b3`), vendored 2026-12-20.
- App/computer tags in `.env.example`: **v0.37.0**.
- Check what is actually running before an upgrade:

```sh
docker inspect rakazo-api-1 --format '{{.Config.Image}}'
docker inspect rakazo-api-1 --format '{{index .RepoDigests 0}}'
```

The live `.env` is host-local; `sync.sh` does not change it. Reconcile
`RAKAZO_IMAGE_TAG` there deliberately before applying an upgrade.

If the Rakazo updater profile is enabled in the live `.env`, confirm it also
uses the overlay (`RAKAZO_COMPOSE_FILE=docker-compose.images.yml:docker-compose.override.yml`)
and the deploy directory (`RAKAZO_DEPLOY_DIR=/home/ubuntu/rakazo`), otherwise an
updater-triggered recreate can omit the override network.

## Apply on the VPS

Run as root from the homelab checkout:

```sh
cd /root/homelab
git pull --ff-only

# Copy the repo-owned Compose files to /home/ubuntu/rakazo and validate them.
bash infra/rakazo/sync.sh
```

Ensure `/home/ubuntu/rakazo/.env` exists and includes:

```sh
MCP_ALLOW_PRIVATE_ENDPOINT=true
RAKAZO_IMAGE_TAG=v0.37.0
RAKAZO_COMPUTER_IMAGE_TAG=v0.37.0
```

To recreate only the containers affected by the override or env change:

```sh
cd /home/ubuntu/rakazo
docker compose --env-file .env \
  -f docker-compose.images.yml \
  -f docker-compose.override.yml \
  up -d --no-deps --no-build api worker
```

To reconcile the full stack:

```sh
cd /home/ubuntu/rakazo
docker compose --env-file .env \
  -f docker-compose.images.yml \
  -f docker-compose.override.yml \
  up -d
```

Recreating containers wipes in-container hotfixes. If still on v0.37.0 and the
upstream fix is not in the image yet, reapply them after recreation:

```sh
bash /root/homelab/infra/rakazo/hotfix/apply-v0.37.0.sh
```

The script patches `/app/apps/{api,worker}/dist/index.js`, saves the original as
`index.js.v0.37.0.orig` inside each container, and restarts `api` and `worker`.
It is idempotent and aborts before writing if the expected v0.37.0 code anchors
are missing. It is not a permanent fix: use a released image containing PR
#9629 and then drop the hotfix.

## Fresh-host bootstrap

```sh
docker network create agent_mcp
mkdir -p /home/ubuntu/rakazo
install -m 0644 infra/rakazo/docker-compose.images.yml /home/ubuntu/rakazo/
install -m 0644 infra/rakazo/docker-compose.override.yml /home/ubuntu/rakazo/
install -m 0600 infra/rakazo/.env.example /home/ubuntu/rakazo/.env
# Fill the required secrets in /home/ubuntu/rakazo/.env; keep MCP_ALLOW_PRIVATE_ENDPOINT=true.
cd /home/ubuntu/rakazo
docker compose --env-file .env \
  -f docker-compose.images.yml \
  -f docker-compose.override.yml \
  up -d
```

If bootstrapping with upstream `install-images.sh` for secrets, do it only as a
one-time starting point; this repo now owns the Compose files. Do not let the
installer overwrite a synced Compose file without reviewing the diff.

## Upgrading the vendored version

1. Pick the new upstream release tag and replace `docker-compose.images.yml`
   from `infra/compose/docker-compose.images.yml` at that tag; update the
   version/provenance comment in this README.
2. Refresh `.env.example` from that tag's `.env.images.example`, preserving the
   local `MCP_ALLOW_PRIVATE_ENDPOINT=true` line and appropriate image pins.
3. Update `RAKAZO_IMAGE_TAG` and `RAKAZO_COMPUTER_IMAGE_TAG` in the live
   `/home/ubuntu/rakazo/.env` deliberately.
4. Run `sync.sh`, inspect the diff against the previous vendored file, and
   validate with `docker compose ... config -q` before recreating anything.
5. Reapply `hotfix/apply-v0.37.0.sh` only if the new image still needs the PR
   #9629 fixes; remove the hotfix directory once the release includes them.

## Verify

Create the shared network once (already present on the VPS):

```sh
docker network create agent_mcp
```

Check that both Rakazo callers and the MCP bridges are attached:

```sh
docker network inspect agent_mcp --format '{{range .Containers}}{{.Name}} {{end}}'
docker exec rakazo-api-1 printenv MCP_ALLOW_PRIVATE_ENDPOINT
docker exec rakazo-worker-1 printenv MCP_ALLOW_PRIVATE_ENDPOINT
docker exec rakazo-api-1 getent hosts komodo-mcp komodo-mcp-ops komodo-secret-mcp
docker exec rakazo-worker-1 getent hosts komodo-mcp komodo-mcp-ops komodo-secret-mcp
```

Expected internal MCP server URLs in Rakazo:

- `http://komodo-mcp:3000/mcp`
- `http://komodo-mcp-ops:3000/mcp`
- `http://komodo-secret-mcp:3000/mcp` (once the secret bridge is configured)

Verify the hotfixes after any container recreation:

```sh
docker exec rakazo-api-1 grep -c 'function expandRequiredOnlyUnions(' /app/apps/api/dist/index.js
docker exec rakazo-worker-1 grep -c 'function expandRequiredOnlyUnions(' /app/apps/worker/dist/index.js
```
