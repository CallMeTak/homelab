# komodo-secret-provisioner MCP

Write-only secret generation for Stack Builder. It generates a random value
inside the server process and creates it directly in Komodo as a secret
Variable. The value is never returned to the MCP client, logged, or written to
Git.

## Tool

`generate_secret(stack, variable, format)`

- `stack`: lowercase stack name for audit/metadata only.
- `variable`: uppercase Komodo Variable name, e.g. `HOMARR_SECRET_ENCRYPTION_KEY`.
- `format`: `hex64` (default; 64 hex chars / 32 bytes), `hex32` (32 hex chars),
  or `base64url` (43 URL-safe chars).
- Returns only `{created, status, stack, variable, format, is_secret}`.
- `status` values include `created`, `already_exists`, `permission_denied`,
  `upstream_auth_failed`, `invalid_request`, `invalid_arguments`,
  `verification_failed`, `submission_unknown`, `upstream_error`.
- **Create-only:** an existing variable is never overwritten and its value is
  never read or returned. Calling again after `submission_unknown` is safe: it
  reports `already_exists` if the first request succeeded.

There are intentionally no read, list, rotate, update, or delete tools.

## Security boundary

- The broker needs an **enabled Komodo Core administrator** API key/secret,
  because Core only permits administrators to create Variables. Keep that
  credential only in `komodo-secret-mcp.env` on the VPS (mode 600); never commit
  it or give it to Stack Builder.
- MCP clients authenticate with `MCP_BEARER_TOKENS` (comma-separated inbound
  bearer tokens). `/health` is unauthenticated and returns only `{"status":"ok"}`.
- The container runs read-only, drops capabilities, and has no Docker socket.
- Keep it off the public internet: it joins only the private `agent_mcp` Docker
  network shared with Rakazo's `api`/`worker` containers, and is never labeled
  for Caddy. Assign it to Stack Builder only; mark `generate_secret` as **Ask**
  in Rakazo so every generation needs Tak's approval.
- The tool never asks for a secret value; only the variable name and format.
