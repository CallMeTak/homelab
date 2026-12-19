# Migration plan

## 0. VPS readiness

- Confirm the PAYG A1 allowance in Billing -> Cost Analysis: 4 OCPU / 24 GB should be $0.
  If it is not, resize back to 2 OCPU / 12 GB and size budgets accordingly.
- Set a budget alert. Add a compartment quota around A1 so an accidental resize cannot bill.

## 1. Repo first

- This branch (`feat/komodo`) is the scaffold: gateway stack, template, docs.
- `./scripts/export-portainer.sh` -> snapshot every stack (compose + env) to a directory
  OUTSIDE Git. This is the input for the Komodo step, not the final home.

## 2. Caddy on the VPS (stateless — reversible)

- Fill `gateway/.env`, bring up `docker-compose.yml` + `docker-compose.komodo.yml` (caddy + authentik + pg + redis) on a
  temporary profile, or start with Caddy alone and a test hostname.
- Prove it: add an explicit `A` record for one hostname -> VPS IP and verify.
- Roll back a hostname by deleting its `A` record.

## 3. Authentik to the VPS (stateful — same version, same secret key, same hostname)

- Keep `AUTHENTIK_SECRET_KEY` and `auth.callmetak.com` identical to unRAID.
- `pg_dump` on unRAID -> restore into the VPS Postgres -> start VPS stack ->
  flip `auth.callmetak.com` A record -> log in to a test app.
- Leave the old unRAID stack stopped (not deleted) for a week.
- Upgrade Authentik afterwards, at leisure.

## 4. Rest of the hostnames

- Order: plain `IP:port` services -> `servers`-network services (port bound to the
  node's tailnet IP, or `tailscale serve`) -> Swarm ingress services (pinned node).
- Per-hostname `A` -> VPS while the wildcard still points at unRAID.
- When all pass: flip the wildcard `A` to the VPS, delete the per-hostname overrides.

## 5. Retire the old edge

- Stop and remove unRAID Caddy, the `servers` network attachment, the Caddy<->overlay
  attachment. unRAID becomes storage + private services only.

## 6. Komodo

- Bring up `gateway/docker-compose.komodo.yml` on the VPS, expose Core tailnet-only via `tailscale serve`.
- Install Periphery on unRAID, RPi, laptop; they dial the VPS over the tailnet.
- Register each exported stack in `apps/<name>/` from the repo:
  restore compose + env into `.env.example`/sops, commit, then create the Komodo
  Stack pointing at the repo -> deploy -> verify -> remove from Portainer.

## 7. Agent gateway (last)

- read-only status tools over an allowlist -> proposal PRs into `apps/` -> write path
  scoped to the old laptop only. Agent never holds Docker socket, Portainer/Komodo
  admin credential, Swarm token, unRAID access, or the Cloudflare token.
