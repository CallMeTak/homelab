# homepage

| | |
|---|---|
| Deploy | Swarm stack `homepage` via Komodo (repo path `apps/homepage`) |
| Swarm services | `homepage` (gethomepage/homepage v2.10.0, pinned by digest, multi-arch) |
| Public route | `caddy=home.callmetak.com`, `caddy.reverse_proxy={{upstreams 3000}}` in `deploy.labels` — no Caddyfile edit |
| Placement | `node.labels.vps == true` (VPS) |
| Ports | none published; service name `homepage` + container port 3000 |
| Volumes | none — config comes from Swarm configs (below) |
| Env | list names in `.env.example`; values live in Komodo stack env |
| Data | none on disk; all content is the YAML in `config/` |
| Owner | Tak |

## Auth

Homepage v2 has a built-in sign-in gate. Enabled here with the single-password
provider:

- `HOMEPAGE_AUTH_ENABLED=true`
- `HOMEPAGE_AUTH_SECRET` — cookie signing secret (≥32 chars); Komodo Variable (generated).
- `HOMEPAGE_AUTH_PASSWORD` — the dashboard password; Komodo Variable (generated). One shared password, no username.
- `HOMEPAGE_EXTERNAL_URL=https://home.callmetak.com` (makes the session cookie Secure)
- `HOMEPAGE_ALLOWED_HOSTS=home.callmetak.com`

Homepage does not rate-limit password attempts; if that becomes a concern,
switch to OIDC (Authentik) via the `HOMEPAGE_OIDC_*` variables, callback
`https://home.callmetak.com/api/auth/callback/homepage-oidc`, or add rate
limiting at the proxy.

## Config in Git (Swarm configs)

`apps/homepage/config/*.yaml` are mounted read-only at `/app/config/` by compose
`configs:` (Swarm config objects `homepage_settings_v1`, `homepage_services_v1`,
`homepage_widgets_v1`, `homepage_bookmarks_v1`). Swarm configs are immutable:
after editing a file, bump its key (`settings_v1` → `settings_v2`) in the
service `configs:` list **and** the top-level `configs:` block, push, then run
Komodo Resource Sync and redeploy the stack. New config object names are created
on deploy; the old `_v1` ones linger in Swarm (safe to ignore).

- `config/settings.yaml` — title, theme, layout (group order/columns).
- `config/services.yaml` — service cards per group with `siteMonitor` on the
  public HTTPS URL. Widgets that need API keys (Immich, SABnzbd, etc.) can be
  added later with `{{HOMEPAGE_VAR_<NAME>}}` placeholders; those keys would
  then become Komodo Variables.
- `config/widgets.yaml` — top-bar info widgets (datetime, search).
- `config/bookmarks.yaml` — bookmark groups.

Komodo's repo clone still contains `apps/homepage/config/` (it clones the whole
repo), so `docker stack deploy` resolves `file: ./config/...` from the run
directory. Only `docker-compose.yml` is listed in `file_paths`.

## Deploy notes

1. Komodo UI → Resource Sync → stack `homepage` appears (`deploy = false`).
2. Add the two Komodo Variables if missing: `HOMEPAGE_AUTH_SECRET`,
   `HOMEPAGE_AUTH_PASSWORD` (secret).
3. Deploy the stack from the UI.
4. Caddy picks the route up from the `caddy.*` labels on the Swarm service; if
   the domain does not answer after a deploy, check caddy-docker-proxy picked up
   the new service (a caddy restart forces regeneration).

Internal-only alternative: drop the `labels:` block from `deploy.labels` if the
dashboard should not be public.
