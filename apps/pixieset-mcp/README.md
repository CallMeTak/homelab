# Pixieset MCP Server

Self-hosted Model Context Protocol (MCP) server for the unofficial Pixieset Studio and Gallery APIs. It exposes Streamable HTTP at `/mcp` and includes a self-contained OAuth 2.1 authorization server for remote clients such as the Gemini app.

## Endpoints

- `POST /mcp` — Streamable HTTP MCP endpoint (requires OAuth 2.1 `Bearer` access token)
- `GET /.well-known/oauth-protected-resource` and `GET /.well-known/oauth-protected-resource/mcp` — RFC 9728 Protected Resource Metadata
- `GET /.well-known/oauth-authorization-server` and `GET /.well-known/openid-configuration` — RFC 8414 Authorization Server Metadata
- `GET /oauth/authorize` and `POST /oauth/authorize` — OAuth 2.1 Authorization Code + PKCE (`S256`) approval screen
- `POST /oauth/token` — Token endpoint (`authorization_code`, `refresh_token`, and `client_credentials` with `client_secret_basic` or `client_secret_post`)
- `POST /oauth/revoke` — RFC 7009 token revocation endpoint
- `GET /session` — Passphrase-protected interactive Pixieset sign-in page (launches Chromium on demand, streams a live interactive canvas over `/session/ws`, captures Studio and Gallery cookies into an encrypted volume, and closes Chromium)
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
| `PIXIESET_BROWSER_SESSION_TTL` | No | `600` | Inactivity timeout in seconds before on-demand Chromium closes |
| `MCP_OAUTH_ALLOWED_REDIRECT_URIS` | No | Google + loopback | Comma-separated exact redirect URIs or safe `/*` / `:*` patterns |
| `MCP_OAUTH_REQUIRE_PKCE` | No | `false` | Set to `true` to require PKCE (`S256`) on all authorization requests |
| `PIXIESET_COOKIE` | Recommended | — | Shared Pixieset browser session cookie header for Studio and Gallery APIs |
| `PIXIESET_STUDIO_COOKIE` | No | `PIXIESET_COOKIE` | Separate session cookie header for `studio.pixieset.com` |
| `PIXIESET_GALLERY_COOKIE` | No | `PIXIESET_COOKIE` | Separate session cookie header for `galleries.pixieset.com` |
| `PIXIESET_CSRF_TOKEN` | No | Auto from `XSRF-TOKEN` | Explicit `X-CSRF-Token` header for write requests |
| `PIXIESET_EMAIL` / `PIXIESET_PASSWORD` | No | — | Optional web login credentials for automatic re-authentication on HTTP 401 (only works if Pixieset 2FA is not triggered) |
| `PIXIESET_ALLOW_WRITES` | No | `true` | Set to `false` to disable registration of all write and delete tools |

## Sign In to Pixieset (No Manual Cookie Copy)

1. Open `https://pixieset-mcp.callmetak.com/session` on your desktop or phone.
2. Enter your `MCP_OAUTH_APPROVAL_PASSWORD` (or `MCP_SESSION_ADMIN_PASSWORD`).
3. Click **Start Pixieset Sign-In**. The server starts Chromium on demand and opens `studio.pixieset.com/login` (which redirects to `accounts.pixieset.com`).
4. Sign in to Pixieset on the live screen (use the text box above the screen on mobile for email, password, or 2FA codes).
5. Once Studio finishes loading, the server automatically completes Gallery SSO, captures both Studio and Gallery cookies, encrypts and saves them to `/data/session.enc`, hot-reloads the MCP client, and closes Chromium.
6. The background keep-alive task pings Pixieset every 30 minutes and saves rotated cookies to `/data/session.enc`. If Pixieset ever expires the session, MCP tool errors include the `https://pixieset-mcp.callmetak.com/session` link so you can sign in again with zero Komodo edits.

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

## Local Development and Testing

```bash
cd apps/pixieset-mcp
uv sync --frozen
uv run pytest -v
```
