# Nodes

| Node | Tailnet name | Hardware | Exposure | Runs |
|---|---|---|---|---|
| Oracle VPS | add here | Ampere A1, ARM64, 4 OCPU / 24 GB (verify PAYG allowance in Cost Analysis) | public 80/443 only | `gateway/` stack: Caddy, Authentik (+postgres, redis), Komodo Core + local Periphery; Rakazo |
| unRAID | add here | — | tailnet only | storage + private stateful services; NO Caddy, NO Authentik after cutover; NO agent reachability |
| RPi | add here | — | tailnet only | small always-on services |
| old laptop | add here | — | tailnet only | agent sandbox node (single-node Docker, no Swarm, no personal data) |

## Exposure classes

- **public** — hostname in `gateway/Caddyfile` + DNS pointing at the VPS.
- **tailnet** — reachable only over Tailscale (`*.ts.net` direct or `tailscale serve`).
- **none** — no network exposure outside the host (storage/personal data).

## Tag ACLs (planned)

- `tag:rakazo` -> `tag:gw` only (gateway MCP)
- `tag:gw` -> `tag:sandbox` (old laptop) only
- nothing -> unRAID except Tak's own devices and replicators that need storage
