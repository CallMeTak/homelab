# Nodes

| Node | Tailnet name | Hardware | Exposure | Runs |
|---|---|---|---|---|
| Oracle VPS | add here | Ampere A1, ARM64, 4 OCPU / 24 GB (verify PAYG allowance in Cost Analysis) | public 80/443 only | Swarm node; `gateway/` stack: Caddy, Authentik (+postgres, redis), Komodo Core + local Periphery; Rakazo |
| unRAID | add here | x86_64, Intel iGPU | tailnet only | Swarm node labelled `storage=true`; storage + Swarm data services pinned here; NO Caddy, NO Authentik after cutover, NO macvlan `br0`, NO agent reachability |
| RPi | add here | ARM64 | tailnet only | small always-on services (adguard if kept: plain Docker, not Swarm) |
| old laptop | add here | — | tailnet only | agent sandbox node (single-node Docker, no personal data) |

## Swarm

- Swarm already operates over Tailscale. `overlay_network` is the external,
  attachable overlay shared with the VPS `gateway/` Caddy.
- Node label `storage=true` on unRAID; all stacks with `/mnt/user` bind mounts
  pin with `node.labels.storage == true`.
- Swarm services publish no ports. Public routing is VPS Caddy -> `overlay_network`
  -> service name:port.
- `br0` macvlan and `servers` bridge are retired once conversion completes.

## Exposure classes

- **public** — hostname in `gateway/Caddyfile` + DNS pointing at the VPS.
- **tailnet** — reachable only over Tailscale (`*.ts.net` direct or `tailscale serve`).
- **none** — no network exposure outside the host (storage/personal data).

## Tag ACLs (planned)

- `tag:rakazo` -> `tag:gw` only (gateway MCP)
- `tag:gw` -> `tag:sandbox` (old laptop) only
- nothing -> unRAID except Tak's own devices and replicators that need storage
