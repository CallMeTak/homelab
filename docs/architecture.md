# Architecture

> Branch `feat/komodo`: proposed target architecture. Nothing here is live yet.

```
INTERNET
   |  *.callmetak.com  -- wildcard A --> VPS public IP (only 80/443 open)
   v
ORACLE VPS  (ARM64, Swarm node; ARM64 4 OCPU / 24 GB - verify PAYG allowance)
  gateway/ stack (bootstrap, deployed from Git by hand)
    Caddy (plain container, publishes 80/443)
      |-- DNS-01 via Cloudflare token; public blocks only; catch-all abort
      |-- authentik.callmetak.com  --> authentik-server:9000   [backend network]
      |-- <service>.callmetak.com --> <swarm-service>:<port> [overlay_network]
      |-- anything else --> abort
    Authentik server + worker (postgres, redis on private `backend` network)
    Komodo Core (127.0.0.1:9120, tailnet-only via tailscale serve)
      |-- Periphery on VPS
      |-- Periphery on unRAID, RPi, laptop  (agents dial out to Core)
    Rakazo (bots + sandboxes)
      |-- gateway MCP (read-only status first)
  Everything else on the VPS is reachable only over the tailnet.

SWARM (Docker Swarm over Tailscale; `overlay_network` is the attachable overlay)
  Public services are Swarm stacks deployed by Komodo from apps/<name>/:
    zipline, immich, jellyfin, fireshare, seerr, sabnzbd
  - No service publishes a port. Caddy reaches them by Swarm service name on
    `overlay_network`; that overlay traffic rides the Tailscale links.
  - All stateful services pin to unRAID with
    `node.labels.storage == true` (bind mounts under /mnt/user).
  - Single replica + `stop-first` update order for databases/redis.
  - Swarm stack-scoped networks (e.g. `zipline`, `immich`) are private to each
    stack; only the public-facing service also joins `overlay_network`.

HOMELAB (tailnet only, never in the public Caddyfile)
  unRAID      storage, personal data, Swarm data services (pinned by label).
              No Caddy, no Authentik, no `br0`/macvlan. No agent reach.
  RPi         small always-on plain-Docker services (e.g. adguard if kept).
  old laptop  agent sandbox node: single-node Docker only, no personal data.
```

## Decisions

- **Stay on Komodo + Docker Swarm.** k3s was considered and rejected as too
  complex for now (no distributed storage worth running; Komodo has no
  Kubernetes support).
- **Public edge (Caddy) and IdP (Authentik) live on the VPS**, because the VPS is
  the always-on box; home can lose power. Authentik admin UI is not in the public
  Caddyfile; reach it via `tailscale serve` on the VPS or an IP matcher.
- **No unRAID ingress, no tailnet upstreams.** Every public service is a Swarm
  service on `overlay_network`; Caddy is a plain container on the VPS (a Swarm
  node) joined to `overlay_network` and `backend`. Nothing in the home network
  needs a published port, and `br0`/macvlan on unRAID is retired.
- **No `servers` bridge network** after conversion: plain-Docker leftovers that
  need to talk to each other use the Swarm or are on the RPi.
- **Placement over HA.** unRAID is a single point of failure for data services;
  that is accepted. Swarm gives one deploy model, not uptime.
- **Swarm deploy constraints.** `docker stack deploy` ignores `env_file`,
  `depends_on`, `container_name`; env lives in the Komodo stack environment and
  is interpolated into compose. Service names are the DNS names.
- **Overlay MTU over Tailscale.** Docker overlay default 1450 vs Tailscale 1280.
  If large responses hang, set the overlay MTU explicitly (`1280` or lower).
  Tak believes this is already fixed in the existing Swarm; re-check.
- **Deploy UI: Komodo** (Core on VPS, Periphery on every node) replaces Portainer.
  - Swarm stacks: attach stack to the Swarm manager, repo path `apps/<name>/`.
  - Repo-backed stacks auto-deploy on push.
  - Secrets: Komodo stack env for now; SOPS/age-encrypted files for real secrets
    if they need to live in Git.
- **adguardhome** is not a Swarm/overlay service (host networking, DNS/DHCP
  ports). Scrap it or keep it plain Docker on the RPi; it is not public.
- **Centralized logging (later):** Grafana + Loki + Alloy, hosted on unRAID
  tailnet-only so logs never land on the internet-facing VPS.
