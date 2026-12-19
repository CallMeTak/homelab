# Migration plan

Target: everything public is a Docker Swarm stack deployed by Komodo; VPS Caddy
is the only public edge and joins `overlay_network` directly. No node ingress.
See `docs/architecture.md`.

## 0. VPS readiness

- Confirm the PAYG A1 allowance in Billing -> Cost Analysis: 4 OCPU / 24 GB should be $0.
  If it is not, resize back to 2 OCPU / 12 GB and size budgets accordingly.
- Set a budget alert. Add a compartment quota around A1 so an accidental resize cannot bill.
- VPS is already a Swarm node (Swarm runs over Tailscale) and `overlay_network`
  is attachable.
- Open 80/tcp, 443/tcp, 443/udp in the Oracle security list / host firewall.

## 1. Repo first

- This branch (`feat/komodo`) holds the Swarm stacks (`apps/<name>/`), gateway
  stack, templates, docs.
- `./scripts/export-portainer.sh` -> snapshot every stack (compose + env) to a
  directory OUTSIDE Git. This is the input for env values, not the final home.
- Collect the unRAID Compose Manager `.env` for immich (values only; keep out of Git).
- On the Swarm manager, label unRAID once so stacks pin there:
  `docker node update --label-add storage=true <unraid-node>` (do NOT label the
  RPi, laptop, or VPS). Check with `docker node inspect <unraid-node> --format '{{json .Spec.Labels}}'`.

## 2. Caddy on the VPS (stateless — reversible)

- Fill `gateway/.env`, bring up `docker-compose.yml` on the VPS (Caddy +
  Authentik + postgres + redis). Caddy publishes 80/443 and joins `backend` +
  `overlay_network`.
- Prove it: add an explicit `A` record for one hostname -> VPS IP and verify.
- Roll back a hostname by deleting its `A` record.

## 3. Authentik to the VPS (stateful — same version, same secret key, same hostname)

- Keep `AUTHENTIK_SECRET_KEY` and `authentik.callmetak.com` identical to unRAID.
- `pg_dump` on unRAID -> restore into the VPS Postgres -> start VPS stack ->
  flip `authentik.callmetak.com` A record -> log in to a test app.
- Leave the old unRAID stack stopped (not deleted) for a week.
- Upgrade Authentik afterwards, at leisure.
- This is the cutover moment for anything that uses `authentik.callmetak.com`.

## 4. Convert and move stacks to Swarm (via Komodo)

- Bring up `gateway/docker-compose.komodo.yml` on the VPS, expose Core
  tailnet-only via `tailscale serve`.
- Install Periphery on unRAID, RPi, laptop (and VPS); they dial Core over the tailnet.
- For each app in `apps/`: create the Komodo Swarm stack (attach to the Swarm
  manager, repo path `apps/<name>/docker-compose.yml`), fill its stack
  environment from the exported `.env`/`stack.env`, then deploy.
- Order:
  1. Stateless first: `fireshare`, `seerr`, `jellyfin`, `sabnzbd`.
  2. `zipline` (postgres + app; expect one restart cycle on first boot).
  3. `immich` (server, ML, redis, postgres; expect restart cycle; data paths unchanged).
- After each stack is healthy: verify its `caddy.*` labels in `deploy.labels`
  (`caddy=<host>`, `caddy.reverse_proxy={{upstreams <port>}}`), check the
  generated config (`caddy docker-proxy` reloads automatically), test over its explicit
  `A -> VPS` record, then stop and remove the old Portainer / Compose Manager
  project (keep its data).
- Do not publish ports on Swarm services. Do not leave `container_name`,
  `env_file`, `depends_on`, or `ports:` in the converted files.

## 5. Retire the old edge

- Stop and remove unRAID Caddy and its macvlan `br0` attachment; remove the
  router's 80/443 port-forward and the `br0` macvlan network if unused.
- `servers` bridge network is retired once no plain-Docker service needs it.
- Flip the wildcard `*.callmetak.com` A record to the VPS; delete per-hostname
  overrides.
- unRAID becomes storage + private Swarm data services (pinned) only.
- `adguardhome`: scrap, or keep plain Docker on the RPi (not public, not Swarm).

## 6. Agent gateway (last)

- read-only status tools over an allowlist -> proposal PRs into `apps/` -> write path
  scoped to the old laptop only. Agent never holds Docker socket, Portainer/Komodo
  admin credential, Swarm token, unRAID access, or the Cloudflare token.

## Rollback

- Per hostname: delete/restore its DNS record.
- Per app stack: old Portainer / Compose Manager project is left stopped, not
  deleted, for a week; its data paths are unchanged.
- Old unRAID Caddy can be restarted until the home port-forward is removed.
