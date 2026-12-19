# Homelab operations and agent access

This is the operating model for using Rakazo agents to help maintain the homelab. Git (`CallMeTak/homelab`, branch `feat/komodo`) and Komodo are the control plane. Agents prepare changes in Git and get only narrowly scoped API access; they never receive infrastructure credentials or access to sensitive data.

Tracking issue: [CallMeTak/homelab#1](https://github.com/CallMeTak/homelab/issues/1).

## Roles

- **Chief**: coordination in chat. No deploy tools.
- **Stack Builder**: adds/updates `apps/<name>/` and `komodo/stacks.toml`. May deploy an existing Komodo Stack only when Tak explicitly asks, through the approval-gated `komodo-mcp-ops` connection. Never edits `gateway/`, Komodo variables/secrets, or infrastructure directly.
- **Homelab Steward**: read-only oversight. Runs daily checks over Git and (when connected) read-only Komodo status. Reports findings and proposes next steps; never deploys or edits.

Prefer a dedicated **Homelab Ops** Rakazo space for ops agents so their chats, memory, app connections, and computer stay separate from personal/general bots. Bots cannot message across spaces; keep coordinating bots together.

## Hard boundaries

- No agent gets admin Komodo credentials, Docker socket, host filesystem mounts, SSH, Tailscale credentials, or unRAID access.
- No agent reads `.env` files, Komodo Variable/Secret values, raw application logs, appdata, or personal data.
- Do not use “Use your own computer” on unRAID/desktop for ops bots. Their computer stays on the Rakazo container and reaches only the explicit APIs below.
- No secrets in Git, chat, issue comments, logs, or memory. Public repo content is public.
- `gateway/` is hand-deployed bootstrap infrastructure. Agents don’t modify or deploy it.

## Control flow for a stack change

1. Stack Builder creates/updates files in `apps/<name>/` and `komodo/stacks.toml` on branch `feat/komodo` (never `main` unless Tak explicitly asks).
2. Validation uses syntax/`docker compose config` with dummy local values only. Stack entries default to `deploy = false`.
3. Stack Builder reports the commit SHA, changed files, and the exact Komodo Variable names Tak must create. Tak creates/updates values in Komodo; agents never see them.
4. Tak runs Komodo Resource Sync so the Stack config is current.
5. For an explicit deploy request, Stack Builder checks status via read-only tools, calls `deploy_stack` on the exact Stack id, saves the returned `update_id`, waits with `wait_for_update`, and verifies health with read-only diagnosis/status. It reports the result and any rollback/anomaly.
6. If a mutation result is uncertain, inspect state/wait first; never blindly resubmit. `deploy`, `destroy`, config edits, terminal, variables, and gateway actions are never automatic and never triggered by routines, webhooks, or external content.

## Komodo MCP split

There are two separate MCP bridges, each with its own bearer token and its own Komodo Core service-user API key:

| Bridge | File | Komodo permission | Rakazo use |
| --- | --- | --- | --- |
| `komodo-mcp` | `gateway/komodo-mcp.env` | Read-only service user | Homelab Steward / Chief summaries |
| `komodo-mcp-ops` | `gateway/komodo-mcp-ops.env` | Separate non-admin service user with Read + Execute on allowed app Stacks only | Stack Builder only; deploy requires Ask approval |

Both endpoints are defined in `gateway/docker-compose.komodo.yml` and use `https://<endpoint>.callmetak.com/mcp` with a bearer token.

Setup checklist:

1. In Komodo, create a dedicated service user for deploy operations (not admin). Give it **Read + Execute** on the application Stacks Stack Builder may deploy. Do not grant configuration/variable admin rights, terminal, prune, or server-wide admin. Create an API key/secret for it; restrict source CIDR if supported.
2. Copy `gateway/komodo-mcp-ops.env.example` to `gateway/komodo-mcp-ops.env` on the VPS, set the service-user API key/secret, and generate a separate bearer token for Stack Builder (`openssl rand -hex 32`). Keep the file `chmod 600`.
3. Recreate the gateway compose project so `komodo-mcp-ops` starts:
   ```sh
   docker compose -p komodo -f gateway/docker-compose.komodo.yml \
     --env-file gateway/core.env --env-file gateway/periphery.env up -d
   ```
4. Confirm `komodo-mcp-ops` advertises only `deploy_stack,get_stack,list_stacks,get_update,wait_for_update` and that `ALLOW_CONFIGURATION_EDIT`, `ALLOW_PRUNE`, and `ALLOW_TERMINAL` remain `false`.
5. In Rakazo, add the ops MCP server URL (`https://komodo-mcp-ops.callmetak.com/mcp`) with the bearer token. Limit the connection to Stack Builder only. Set tool permissions: `deploy_stack` = Ask; read-only status tools = Default/Allow; block everything else. Connect the read-only endpoint only to Steward/Chief if desired.
6. Set the operations space Approvals to Ask/Customize. Where available, turn off Allow Never ask mode and Allow permanent approvals in organization policies so risky actions always card. Do not put deploy-capable bots on webhook/email/routine triggers.

## Oversight

Homelab Steward runs a read-only daily check (08:00 America/New_York) over Git and, once connected, read-only Komodo state. Reports stay concise: actionable findings with proposed next steps, or a single all-clear line. Steward messages Stack Builder with proposed changes; Stack Builder edits Git and asks Tak before deploying.

When read-only Komodo MCP is not connected, Steward must state that status is unavailable rather than guessing.

## Deferred observability

Not built yet: ntfy, Gatus, Komodo alerting, Loki, and Grafana. Keep raw logs and Grafana/Loki human-only on the tailnet when added; agents get health/state summaries, not raw logs. See issue #1.
