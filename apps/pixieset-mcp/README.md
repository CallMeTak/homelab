# Pixieset MCP Server

Self-hosted Model Context Protocol (MCP) server for the unofficial Pixieset Studio and Gallery APIs. It exposes Streamable HTTP at `/mcp` and includes a self-contained OAuth 2.1 authorization server for remote clients such as the Gemini app.

## Endpoints

- `POST /mcp` — Streamable HTTP MCP endpoint (requires OAuth 2.1 `Bearer` access token)
- `GET /.well-known/oauth-protected-resource` and `GET /.well-known/oauth-protected-resource/mcp` — RFC 9728 Protected Resource Metadata
- `GET /.well-known/oauth-authorization-server` and `GET /.well-known/openid-configuration` — RFC 8414 Authorization Server Metadata
- `GET /oauth/authorize` and `POST /oauth/authorize` — OAuth 2.1 Authorization Code + PKCE (`S256`) approval screen
- `POST /oauth/token` — Token endpoint (`authorization_code`, `refresh_token`, and `client_credentials` with `client_secret_basic` or `client_secret_post`)
- `POST /oauth/revoke` — RFC 7009 token revocation endpoint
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
| `MCP_OAUTH_APPROVAL_PASSWORD` | No | — | Optional passphrase required on `/oauth/authorize` before issuing an authorization code |
| `MCP_OAUTH_ALLOWED_REDIRECT_URIS` | No | Google + loopback | Comma-separated exact redirect URIs or safe `/*` / `:*` patterns |
| `MCP_OAUTH_REQUIRE_PKCE` | No | `false` | Set to `true` to require PKCE (`S256`) on all authorization requests |
| `PIXIESET_COOKIE` | Recommended | — | Shared Pixieset browser session cookie header for Studio and Gallery APIs |
| `PIXIESET_STUDIO_COOKIE` | No | `PIXIESET_COOKIE` | Separate session cookie header for `studio.pixieset.com` |
| `PIXIESET_GALLERY_COOKIE` | No | `PIXIESET_COOKIE` | Separate session cookie header for `galleries.pixieset.com` |
| `PIXIESET_CSRF_TOKEN` | No | Auto from `XSRF-TOKEN` | Explicit `X-CSRF-Token` header for write requests |
| `PIXIESET_EMAIL` / `PIXIESET_PASSWORD` | No | — | Optional web login credentials for automatic re-authentication on HTTP 401 (only works if Pixieset 2FA is not triggered) |
| `PIXIESET_ALLOW_WRITES` | No | `true` | Set to `false` to disable registration of all write and delete tools |

## Obtain Pixieset Session Cookies

Pixieset does not provide official API keys or OAuth tokens. Both APIs use web session cookies:

1. Sign in to `https://studio.pixieset.com/login` (and `https://galleries.pixieset.com/login` if your Gallery session uses a separate cookie).
2. Open browser DevTools -> Network tab and select any request to `/api/v1/...`.
3. Copy the `Cookie` request header value into the `PIXIESET_STUDIO_COOKIE` (or `PIXIESET_COOKIE`) Komodo secret variable.
4. If the request includes `X-CSRF-Token`, copy it into `PIXIESET_CSRF_TOKEN`. Otherwise the server reads `XSRF-TOKEN` from the cookie automatically.
5. Call the `verify_pixieset_auth` tool to confirm Studio and Gallery authentication. Refresh the cookie in Komodo if Pixieset returns HTTP 401.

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
