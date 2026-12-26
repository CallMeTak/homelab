# Pixieset MCP Server

Self-hosted Model Context Protocol (MCP) server for the unofficial Pixieset Studio and Gallery APIs. It exposes Streamable HTTP at `/mcp` and includes a self-contained OAuth 2.1 authorization server for remote clients such as the Gemini app.

## Endpoints

- `POST /mcp` — Streamable HTTP MCP endpoint (requires OAuth 2.1 `Bearer` access token)
- `GET /.well-known/oauth-protected-resource` and `GET /.well-known/oauth-protected-resource/mcp` — RFC 9728 Protected Resource Metadata
- `GET /.well-known/oauth-authorization-server` and `GET /.well-known/openid-configuration` — RFC 8414 Authorization Server Metadata
- `GET /oauth/authorize` and `POST /oauth/authorize` — OAuth 2.1 Authorization Code + PKCE (`S256`) approval screen
- `POST /oauth/token` — Token endpoint (`authorization_code`, `refresh_token`, and `client_credentials` with `client_secret_basic` or `client_secret_post`)
- `POST /oauth/revoke` — RFC 7009 token revocation endpoint
- `GET /session` — Passphrase-protected session status dashboard and manual cookie fallback form
- `POST /session/sync` — Passphrase-authenticated endpoint for the 1-click Chrome/Edge extension (`apps/pixieset-mcp/extension/`)
- `GET /health` — Unauthenticated health probe (`{"status":"ok"}`)

Access tokens and refresh tokens are signed with HMAC-SHA256 using `MCP_TOKEN_SIGNING_SECRET` (or a key derived from `MCP_OAUTH_CLIENT_SECRET`), so active Gemini sessions survive container restarts.

## Environment Variables

Configure secrets as secret Komodo Variables (never commit real values to Git):

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `PIXIESET_MCP_IMAGE` | Yes (Swarm) | — | Container image reference, for example `ghcr.io/callmetak/pixieset-mcp:v0.1.0@sha256:...` |
| `MCP_PUBLIC_URL` | Yes | — | Public HTTPS origin, for example `https://pixieset-mcp.callmetak.com` |
| `MCP_OAUTH_CLIENT_ID` | Yes | — | Pre-registered OAuth 2.1 Client ID entered in the Gemini app |
| `MCP_OAUTH_CLIENT_SECRET` | Yes | — | Pre-registered OAuth 2.1 Client Secret entered in the Gemini app (`openssl rand -hex 32`) |
| `MCP_TOKEN_SIGNING_SECRET` | No | Derived | Optional dedicated HMAC key (`openssl rand -hex 32`) for signing access and refresh tokens |
| `MCP_OAUTH_APPROVAL_PASSWORD` | Yes for `/session` | — | Passphrase required on `/oauth/authorize` and (by default) on `/session` |
| `MCP_SESSION_ADMIN_PASSWORD` | No | `MCP_OAUTH_APPROVAL_PASSWORD` | Optional separate passphrase for `/session` |
| `PIXIESET_SESSION_FILE` | No | `/data/session.enc` | Path for the Fernet-encrypted persistent cookie store |
| `PIXIESET_KEEPALIVE_SECONDS` | No | `1800` | Keep-alive interval in seconds (`0` disables keep-alive) |
| `MCP_OAUTH_ALLOWED_REDIRECT_URIS` | No | Google + loopback | Comma-separated exact redirect URIs or safe `/*` / `:*` patterns |
| `MCP_OAUTH_REQUIRE_PKCE` | No | `false` | Set to `true` to require PKCE (`S256`) on all authorization requests |
| `PIXIESET_COOKIE` | Recommended | — | Shared Pixieset browser session cookie header for Studio and Gallery APIs |
| `PIXIESET_STUDIO_COOKIE` | No | `PIXIESET_COOKIE` | Separate session cookie header for `studio.pixieset.com` |
| `PIXIESET_GALLERY_COOKIE` | No | `PIXIESET_COOKIE` | Separate session cookie header for `galleries.pixieset.com` |
| `PIXIESET_CSRF_TOKEN` | No | Auto from `XSRF-TOKEN` | Explicit `X-CSRF-Token` header for write requests |
| `PIXIESET_EMAIL` / `PIXIESET_PASSWORD` | No | — | Optional web login credentials for automatic re-authentication on HTTP 401 (only works if Pixieset 2FA is not triggered) |
| `PIXIESET_ALLOW_WRITES` | No | `true` | Set to `false` to disable registration of all write and delete tools |

## Sync Pixieset Session in One Click (Works With Google OAuth)

1. Open `chrome://extensions` (or `edge://extensions`) in your desktop browser and enable **Developer mode**.
2. Click **Load unpacked** and select `apps/pixieset-mcp/extension/`.
3. Sign in to `https://studio.pixieset.com/` and `https://galleries.pixieset.com/` in your normal browser (including Google OAuth).
4. Click the **Pixieset MCP Session Sync** extension icon, enter your server URL (`https://pixieset-mcp.callmetak.com`) and your `MCP_OAUTH_APPROVAL_PASSWORD` (saved locally in browser storage), and click **Sync Session**.
5. The extension reads the `HttpOnly` Studio and Gallery cookies plus any per-surface `<meta name="csrf-token">` values and posts them to `/session/sync`. The server verifies both APIs immediately and writes them to encrypted `/data/session.enc`.
6. The background keep-alive task pings Studio and Gallery every 30 minutes and saves rotated cookies automatically. If a session ever expires, click **Sync Session** in the extension (or open `https://pixieset-mcp.callmetak.com/session`) with zero Komodo edits or redeploys.

## Connect From the Gemini App

1. Run the manual GitHub Actions workflow **Build Pixieset MCP** (`workflow_dispatch`) to publish `ghcr.io/callmetak/pixieset-mcp:<tag>` (multi-arch `linux/arm64` and `linux/amd64`). New GHCR packages default to **Private**.
2. In Komodo (**Settings -> Providers**), configure a `ghcr.io` registry account for username `CallMeTak` with a GitHub Classic PAT that has only the `read:packages` scope (`komodo/stacks.toml` sets `registry_provider = "ghcr.io"`, `registry_account = "CallMeTak"`, and `extra_args = ["--with-registry-auth"]`).
3. Create the required secret Komodo Variables (`PIXIESET_MCP_OAUTH_CLIENT_ID`, `PIXIESET_MCP_OAUTH_CLIENT_SECRET`, `PIXIESET_MCP_OAUTH_APPROVAL_PASSWORD`, `PIXIESET_STUDIO_COOKIE`, `PIXIESET_GALLERY_COOKIE`, `PIXIESET_CSRF_TOKEN`).
4. Run Komodo Resource Sync for `komodo/stacks.toml` and deploy the `pixieset-mcp` stack.
5. In the Gemini app custom connector settings, set:
   - **MCP Server URL:** `https://pixieset-mcp.callmetak.com/mcp`
   - **Client ID:** value of `MCP_OAUTH_CLIENT_ID`
   - **Client Secret:** value of `MCP_OAUTH_CLIENT_SECRET`
6. If Gemini shows a Redirect URI not already in the defaults (`https://vertexaisearch.cloud.google.com/oauth-redirect`, `https://gemini.google.com/*`, `https://business.gemini.google/*`), add it to `MCP_OAUTH_ALLOWED_REDIRECT_URIS` and redeploy.
7. Complete the OAuth sign-in prompt in your browser and approve access.

## Learn and Test New Pixieset Endpoints

1. Open the **Pixieset MCP Session Sync** extension and click **Start Recording**.
2. Click through any actions in `studio.pixieset.com` or `galleries.pixieset.com` (for example, create or rename a set). The extension captures sanitized `/api/*` JSON requests and responses without DevTools or cookies.
3. Click **Stop Recording**, then click **Download JSON** (or export a sanitized `.har` file from Chrome DevTools).
4. Extract normalized schemas and identify unimplemented endpoints:
   ```bash
   cd apps/pixieset-mcp
   uv run python scripts/learn_api.py path/to/pixieset-api-capture.json --md-out discovered-api.md --json-out discovered-api.json
   ```
5. Test any newly discovered endpoint immediately from Gemini with `pixieset_custom_request(surface, path, method, params, json_body)` before adding a dedicated tool.

## Local Development and Testing

```bash
cd apps/pixieset-mcp
uv sync --frozen
uv run pytest -v
```
