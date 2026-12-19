# Architecture

> Branch `feat/komodo`: proposed target architecture. Nothing here is live yet.

```
INTERNET
   |  *.callmetak.com  -- wildcard A --> VPS public IP (only 80/443 open)
   v
ORACLE VPS  (ARM64, 4 OCPU / 24 GB - verify PAYG allowance in Cost Analysis)
  gateway/ stack (bootstrap, deployed from Git by hand)
    Caddy  -- DNS-01 via Cloudflare token; public blocks only; catch-all abort
      |-- auth.callmetak.com  --> authentik-server:9000
      |                          (worker + postgres + redis, private network)
      |-- <service>.callmetak.com --> http://<node>.ts.net:<port>  (tailnet)
      |-- anything else --> abort
    Komodo Core (127.0.0.1:9120, tailnet-only via tailscale serve)
      |-- Periphery on VPS
      |-- Periphery on unRAID, RPi, laptop  (agents dial out to Core)
    Rakazo (bots + sandboxes)
      |-- gateway MCP (read-only status first)
  Everything else on the VPS is reachable only over the tailnet.

HOMELAB (tailnet only, never in the public Caddyfile)
  unRAID      storage, personal data, private stateful services. No agent reach.
  RPi         small always-on services.
  old laptop  agent sandbox node: single-node Docker only, no Swarm, no personal data.
  Swarm       shrank to genuinely multi-node services; no cross-node volumes;
              single-node stacks with local named volumes preferred.
```

## Decisions

- Public edge (Caddy) and IdP (Authentik) move together to the VPS, because the
  VPS is the always-on central box; home can lose power.
- Upstreams from Caddy are tailnet names, not shared Docker networks. Tiers:
  - host port published on the node       -> `http://<node>.ts.net:<port>`
  - bound to 127.0.0.1                    -> `tailscale serve` on the node, Caddy -> `https://<svc>.<tailnet>.ts.net`
  - Swarm ingress stack                   -> any pinned node's `<node>.ts.net:<port>`
  - VPS-local containers                  -> container name on the `edge` network
- Authentik admin UI is NOT in the public Caddyfile; reach it via `tailscale serve`
  on the VPS (or an IP matcher limited to the tailnet).
- Deploy UI: Komodo (Core on VPS, Periphery on every node) replaces Portainer.
  - Plain-Docker compose stacks: `server = <node>`
  - Swarm stacks: `swarm = <manager>`
  - Repo-backed stacks auto-deploy on push; definitions themselves can be put
    under Resource Sync so the UI is a viewer/approver.
  - Secrets: SOPS/age-encrypted files in the repo for real secrets (passed to
    compose by a wrapper), Komodo Variables for convenience.
- Centralized logging (later): Grafana + Loki + Alloy, hosted on unRAID
  tailnet-only so logs never land on the internet-facing VPS.
