# jazzy

| | |
|---|---|
| Deploy | Swarm stack `jazzy` via Komodo (repo path `apps/jazzy`) |
| Swarm services | `jazzy` (`nginx:1.29-alpine`, pinned by digest, amd64 + arm64) |
| Public route | `caddy=jazzy.callmetak.com`, `caddy.reverse_proxy={{upstreams 80}}` in `deploy.labels` — no Caddyfile edit |
| Placement | `node.labels.vps == true` (VPS) |
| Ports | none published; service name `jazzy` + container port 80 |
| Volumes | none — the page is mounted from a Swarm config |
| Env | `TZ` (optional, defaults to `America/New_York`); no secrets or Komodo Variables |
| Data | none on disk; everything is `site/index.html` |
| Owner | Tak |

## Page

`apps/jazzy/site/index.html` is a self-contained Y2K page that only says
"HI JAZZY" — chrome gradient text, scrolling chrome tickers, CSS starfield with
canvas twinkling/shooting stars, floating sparkles, CRT scanlines, a
holographic halo and click/cursor sparkle bursts. No external fonts, images,
scripts or trackers. Animations collapse under
`prefers-reduced-motion: reduce`.

The file is mounted read-only at `/usr/share/nginx/html/index.html` by compose
`configs:` (Swarm config object `jazzy_site_v1`). Swarm configs are immutable:
after editing `site/index.html`, bump the key (`site_v1` → `site_v2`) in the
service `configs:` list **and** the top-level `configs:` block, push, then run
Komodo Resource Sync and redeploy the stack. Old config objects linger in Swarm
(safe to ignore). Komodo's repo clone already contains
`apps/jazzy/site/index.html`, so `docker stack deploy` resolves
`file: ./site/index.html` from the run directory; only `docker-compose.yml` is
listed in `file_paths`.

## Deploy notes

1. Komodo UI → Resource Sync → stack `jazzy` appears (`deploy = false`).
2. No Komodo Variables are required.
3. Deploy the stack from the UI.
4. Caddy picks the route up from the `caddy.*` labels on the Swarm service; if
   `jazzy.callmetak.com` does not answer after a deploy, check
   caddy-docker-proxy picked up the new service (a caddy restart forces
   regeneration).
