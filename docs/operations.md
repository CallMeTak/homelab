# Homelab operations and agent access

This is the operating model for using Rakazo agents to help maintain the homelab. Git (`CallMeTak/homelab`, branch `feat/komodo`) and Komodo are the control plane. Agents prepare changes in Git and get only narrowly scoped API access; they never receive infrastructure credentials or access to sensitive data.

Tracking issue: [CallMeTak/homelab#1](https://github.com/CallMeTak/homelab/issues/1).

## Enforcement model (read this first)

Every safety control falls into one of three categories:

| Control | What it means | Can a confused or prompt-injected bot bypass it? |
| --- | --- | --- |
| **Approval card (runtime)** | Rakazo holds a specific tool call before it runs and resumes it only after Tak picks **Allow once**. Deny or an expired card means the tool does not execute. Requires the tool's rule to be **Ask** and **Never ask** mode off. Permanent approvals must stay on elsewhere so saved Allow rules for read-only status tools apply without a card; keep this tool on Ask and never choose Always allow on its card. | No, for that tool call. |
| **Capability boundary** | The tool, MCP tool, API permission, credential, or network path does not exist for the bot. | No. The request fails or the tool is never offered. |
| **Prompt instruction** | The bot is told what it may or may not do. | Yes. This is defense in depth and clarity only. |

**Rule:** if Tak wants to approve something first, the control must be an **approval card** or a **capability boundary** — never an instruction. Instructions must never be listed as the reason a boundary is safe.

Programmatic approval is per tool call, not semantic intent:

- `Ask` on `deploy_stack` gates that exact tool. It does not gate `docker stack deploy` run through a shell, another write tool, or a different MCP server.
- Every tool that can change state, send data out, or run arbitrary commands needs its own **Ask** or **Block** rule. If a broad tool such as shell or browser is allowed, it can act outside the scoped API.
- **Never ask** bypasses Ask rules, so keep it off in Organization → Policies. **Permanent approvals** must stay on so saved **Allow** rules for read-only MCP status tools apply without a card; they only bypass Ask for tools you explicitly set to Always allow, so keep risky tools on Ask/Block and never choose Always allow on a deploy card.
- Review the arguments on the approval card; the card proves Tak approved that exact call, not that the bot's plan is correct.

## Control matrix

Status legend: **Built** = present in repo/config; **Active** = verified in the running system; **Verify** = must be confirmed in Rakazo/GitHub/Komodo before relying on it.

| Action or boundary | Wanted control | Enforcement mechanism | Status (2026-12-20) |
| --- | --- | --- | --- |
| Deploy or update an existing Komodo Stack | Tak approves first | Rakazo MCP tool `deploy_stack` = **Ask**; only Stack Builder has `komodo-mcp-ops`; its Komodo service user has **Execute** on allowed app Stacks only | **Active** (capability, registry audit 2026-12-20): `komodo-mcp-ops` is in Stack Builder's registry only, and `deploy_stack` is its sole mutation-capable tool. **Confirmed 2026-12-20**: Rakazo `deploy_stack` = **Ask** rule saved + Preview. **Confirmed 2026-12-20** (Tak): Komodo service user is non-admin and scope-limited to Read + Execute on allowed app Stacks only; API key has no expiry/IP allowlist by design |
| Read stack/server/update status and health | Allowed without a card | Read-only `komodo-mcp` bridge advertises status tools only and uses a read-only service user; Komodo **Read** masks known secrets and exposes no Logs/Terminal/Inspect tools | **Active** (registry audit 2026-12-20): read-only bridge live and connected; Chief and Homelab Steward each see exactly the 12 read-only tools. **Confirmed 2026-12-20**: read-only status tools allow without a card. **Confirmed 2026-12-20** (Tak): Komodo service user is non-admin and Read-only; API key has no expiry/IP allowlist by design |
| Edit Komodo Stack config, Variables/Secrets, or run Resource Sync | Never by an agent; Tak does it in Komodo | Neither bridge advertises config, variable, secret, or sync tools; `ALLOW_CONFIGURATION_EDIT=false`; Rakazo blocks every other MCP tool | **Active** (registry audit 2026-12-20): neither bridge exposes config/variable/secret/sync tools. **Verify**: Rakazo Block rules for any non-allowlisted MCP tool |
| Destroy, remove, prune, stop, scale, terminal, raw container logs | Never by an agent | Tools not advertised; `ALLOW_PRUNE=false`, `ALLOW_TERMINAL=false`; Rakazo tool rules **Block** all non-allowlisted MCP tools; contract is Execute only (never Write/admin) | **Active** (capability, registry audit 2026-12-20): neither bridge exposes destroy/prune/terminal/log tools. **Verify**: Rakazo Block rules for non-allowlisted tools |
| Edit `apps/**` and `komodo/stacks.toml` on `feat/komodo` | Tak approves each write | GitHub MCP write tools set to **Ask**; fine-grained GitHub token limited to `CallMeTak/homelab` | **Confirmed 2026-12-20** (Tak): GitHub token is fine-grained and limited to CallMeTak/homelab. **Verify**: GitHub write tool rules. Note (2026-12-20): Rakazo's GitHub connection is space-scoped only, so Steward also sees the 47 GitHub tools incl. writes; Tak chose to leave it as-is → prompt-only for Steward |
| Edit `main` or `gateway/` | Must not happen without Tak | Branch protection/ruleset on `main`; ideally keep `gateway/` in a separately protected path or separate repo because a repo token cannot be path-limited. Until then, only the approval card on GitHub writes plus instruction not to edit `gateway/`. | **Not fully enforced** — `gateway/` is steering + human card review only |
| Push code, open/merge PRs, post issue/PR comments | Tak approves or is blocked | GitHub write tools **Ask** (or **Block** if the bot does not need them); deploy-capable bots are not on webhook/email/issue triggers | **Verify** tool rules and triggers |
| Give GitHub access to only some bots in Homelab Ops | Steward gets no GitHub capability | Rakazo's GitHub connection is scoped per space only — no per-bot toggle in the UI | **Not enforceable in Rakazo today** — with all three bots in Homelab Ops, Steward sees GitHub tools too; Tak accepted this on 2026-12-20 (prompt-only boundary for Steward) |
| Run shell commands or use the bot computer | Tak approves each command, or no capability | For ops bots set shell to **Ask** or **Block**; disable unneeded tools in bot Advanced → Tools; never enable “Use your own computer”; no Docker socket, SSH, Tailscale, or unRAID credentials | **Steering only today** until tool rules are set |
| Read `.env`, Komodo Variable/Secret values, appdata, raw logs, personal data | Never; no approval path | No secret values in agent APIs, Git, bot memory, or the Team Computer; Komodo Read masks known secrets; no Logs/Inspect/Terminal tools; agents have no host mounts or credentials | **Partial** — API side is capability-limited; if secrets are placed on the Team Computer, shell could read them unless shell is disabled/Ask |
| Deploy `gateway/`, change DNS/certs, or run infrastructure commands | Human-only | No gateway/DNS credentials in Rakazo bots, MCP servers, or Team Computer; not exposed as a tool | **Steering only if credentials become reachable** — keep them off bot computers and APIs |
| Change bot instructions, routines, or save approvals/rules | Tak approves | Rakazo always-asks in Ask/Auto for instruction changes and rule suggestions; Never ask disabled org-wide | **Active** (Tak confirmed 2026-12-20): Never ask off, permanent approvals on, saved Allow rules only on read-only MCP status tools |

## Rakazo configuration required for enforcement

These settings make the approval cards real. Do not treat an **Ask** entry as enforced until it is saved, Never ask is off, and Preview shows Ask. Confirmed in the Rakazo UI by Tak on 2026-12-20: Allow Never ask mode off, Allow permanent approvals on, Preview shows deploy_stack → Ask and a read-only status tool → Allow without a card, and no deploy/write tool is in the saved Allow list.

1. **Organization policies:** Settings → Organization → Policies → turn off **Allow Never ask mode**, but keep **Allow permanent approvals** on. Saved **Allow** rules for read-only MCP status tools need permanent approvals to apply without prompting; Never ask off still makes a saved Never ask fall back to Ask. Keep risky tools on Ask/Block and never choose Always allow on a deploy card.
2. **Approvals mode:** Settings → Approvals → **Ask**. If the Homelab Ops space should differ, open that space's settings and choose **Customize** next to Approvals.
3. **Per-tool rules:** Settings → Approvals (or the bot's tool permissions when the MCP server is added):
   - `komodo-mcp-read-only` (Rakazo's name for the `komodo-mcp` bridge; Chief and Steward): status tools **Allow**; everything else **Block**. Never assign it to a bot that needs no Komodo access.
   - `komodo-mcp-ops` (Stack Builder only): `deploy_stack` = **Ask**; `get_stack`, `list_stacks`, `get_update`, `wait_for_update` = **Allow**; every other tool = **Block**.
   - GitHub write tools (`create_or_update_file`, `push_files`, `create_pull_request`, `merge_pull_request`, `add_issue_comment`, etc.) = **Ask** for Stack Builder; block the ones a bot does not need. Read-only GitHub tools can be Allow.
   - Shell / computer / browser / messaging / payments = **Block** for ops bots unless a specific need is documented; shell at minimum **Ask**.
4. **Disable unneeded tools:** each bot → Advanced → Tools → disable tools the bot should never call. This removes the capability rather than relying on instructions.
5. **Assign MCP servers narrowly:** connect `komodo-mcp-ops` only to Stack Builder; connect `komodo-mcp-read-only` only to Steward (and Chief if needed). Do not let a shared/default-space bot inherit the deploy server.
6. **No external triggers for deploy-capable identities:** Stack Builder stays chat-driven. Do not attach webhooks, email, or routines to it. A routine or automated comment workflow gets a non-deploy assistant with read-only or GitHub-only tools.
7. **Verify with Preview:** Settings → Approvals → **Preview** before use: a sample `deploy_stack` call must resolve to **Ask**, and every destructive/other MCP tool to **Block**. Unattended approval cards expire after 30 minutes by default and count as denied.

## Capability scoping that must stay true

- **Komodo identities:** separate non-admin service users for read-only and deploy. Read-only user gets only Stack/Server Read on intended resources. Deploy user gets Execute on the allowed app Stacks only — no admin, Write, Variables/Secrets, terminal, prune, or server-wide access. Tak's current Komodo API keys have no expiry or IP allowlist (accepted risk); rotate if exposed.
- **MCP bridges:** keep `komodo-mcp` tools limited to status tools and `ALLOW_OPERATE=false`. Keep `komodo-mcp-ops` tools limited to `deploy_stack,get_stack,list_stacks,get_update,wait_for_update`; keep `ALLOW_CONFIGURATION_EDIT`, `ALLOW_PRUNE`, `ALLOW_TERMINAL` false. Re-check the advertised tool list after every image update or env change.
- **GitHub:** use a fine-grained token limited to `CallMeTak/homelab` with minimal permissions. Protect `main` with a ruleset. For a true boundary around `gateway/`, use a ruleset/path restriction or a separate repo; do not claim path isolation from prompts alone.
- **Computers:** ops bots use the Team Computer only; never connect “Use your own computer”; never mount appdata, `/mnt/user`, Docker socket, SSH keys, or Tailscale credentials. Keep real `.env` files and Komodo secrets off the Team Computer.
- **New tools:** adding an MCP server or enabling a tool is a capability change. Review its tools in Settings → Approvals → Preview and set Block/Ask before assigning it; do not assume it inherits another server's restrictions.

## What remains prompt-only today (not a safety control)

These are instructions/process, not enforcement until the listed mechanism exists:

- “Do not edit `gateway/` or `main`” — relies on instructions and human review of approval cards until a path ruleset or separate repo exists.
- “Do not read secrets or personal data” — only enforced where the capability is actually absent. If a secret file is on the Team Computer, a shell tool can read it unless shell is disabled/Ask.
- “Validate with dummy values” and “only deploy when Tak asks” — sequencing is prompt-driven; only the actual `deploy_stack` tool call is gated when its Ask rule is saved.
- “Do not deploy from routines or external content” — keep deploy-capable bots off those triggers; otherwise an approval card is still the last line of defense, not the trigger policy.
- Role boundaries (Chief no deploy, Steward read-only) — enforce by assigning no write/deploy tools and no `komodo-mcp-ops`, not just by role instructions.

## Roles

- **Chief**: coordination in chat. No deploy tools and no `komodo-mcp-ops`.
- **Stack Builder**: adds/updates `apps/<name>/` and `komodo/stacks.toml`. May deploy an existing Komodo Stack only when Tak explicitly asks and approves the card, through `komodo-mcp-ops`. Never edits `gateway/`, Komodo variables/secrets, or infrastructure directly.
- **Homelab Steward**: read-only oversight. Runs daily checks over Git and (when connected, read-only) Komodo status. Reports findings and proposes next steps; never deploys or edits.

Prefer a dedicated **Homelab Ops** Rakazo space for ops agents so their chats, memory, app connections, and computer stay separate from personal/general bots. Bots cannot message across spaces; keep coordinating bots together.

## Hard boundaries

- No agent gets admin Komodo credentials, Docker socket, host filesystem mounts, SSH, Tailscale credentials, or unRAID access. These are capability boundaries, not only instructions.
- No agent reads `.env` files, Komodo Variable/Secret values, raw application logs, appdata, or personal data. Enforce by not exposing those capabilities; keep secrets off the Team Computer.
- Do not use “Use your own computer” on unRAID/desktop for ops bots. Their computer stays on the Rakazo container and reaches only the explicit APIs below.
- No secrets in Git, chat, issue comments, logs, or memory. The repo is public.
- `gateway/` is hand-deployed bootstrap infrastructure. Agents don’t modify or deploy it; path protection is still required for enforcement (see table).

## Control flow for a stack change

1. Stack Builder creates/updates files in `apps/<name>/` and `komodo/stacks.toml` on branch `feat/komodo` (never `main` unless Tak explicitly asks). GitHub writes are approval-gated where configured.
2. Validation uses syntax/`docker compose config` with dummy local values only. Stack entries default to `deploy = false`.
3. Stack Builder reports the commit SHA, changed files, and the exact Komodo Variable names Tak must create. Tak creates/updates values in Komodo; agents never see them.
4. Tak runs Komodo Resource Sync so the Stack config is current.
5. For an explicit deploy request, Stack Builder checks status via read-only tools, calls `deploy_stack` on the exact Stack id (Rakazo `Ask` card must be approved), saves the returned `update_id`, waits with `wait_for_update`, and verifies health with read-only status. It reports the result and any rollback/anomaly.
6. If a mutation result is uncertain, inspect state/wait first; never blindly resubmit. `deploy`, `destroy`, config edits, terminal, variables, and gateway actions are never automatic and never triggered by routines, webhooks, or external content.

## Komodo MCP split

There are two separate MCP bridges, each with its own bearer token and its own Komodo Core service-user API key:

| Bridge | Endpoint | File | Komodo permission | Rakazo server name → who has it (verified 2026-12-20) |
| --- | --- | --- | --- | --- |
| `komodo-mcp` | `http://komodo-mcp-proxy:3000/mcp` (Rakazo internal `agent_mcp` via `komodo-mcp-proxy`) | `gateway/komodo-mcp.env` | Read-only service user | `komodo-mcp-read-only` → Chief and Homelab Steward (12 read-only tools each) |
| `komodo-mcp-ops` | `http://komodo-mcp-proxy:3001/mcp` (Rakazo internal `agent_mcp` via `komodo-mcp-proxy`) | `gateway/komodo-mcp-ops.env` | Separate non-admin service user with Read + Execute on allowed app Stacks only | `komodo-mcp-ops` → Stack Builder only (`deploy_stack`, `get_stack`, `list_stacks`, `get_update`, `wait_for_update`); deploy requires Ask approval |

Both endpoints are defined in `gateway/docker-compose.komodo.yml` and use `http://komodo-mcp-proxy:<port>/mcp` over the private `agent_mcp` Docker network with a bearer token. `komodo-mcp-proxy` is an internal Caddy container that only rewrites the `Host` header to `localhost`, because komodo-mcp v0.9.0 rejects Docker service hostnames (`403 Forbidden: Host header is not allowed`). No host ports are published; external Caddy has no route to them. Rakazo's `api` and `worker` join `agent_mcp` and need `MCP_ALLOW_PRIVATE_ENDPOINT=true` in `/root/homelab/infra/rakazo/.env`; see `infra/rakazo/README.md`.

Setup checklist:

1. In Komodo, create a dedicated service user for deploy operations (not admin). Give it **Read + Execute** on the application Stacks Stack Builder may deploy. Do not grant configuration/variable admin rights, terminal, prune, or server-wide admin. Create an API key/secret for it; restrict source CIDR if supported.
2. Copy `gateway/komodo-mcp-ops.env.example` to `gateway/komodo-mcp-ops.env` on the VPS, set the service-user API key/secret, and generate a separate bearer token for Stack Builder (`openssl rand -hex 32`). Keep the file `chmod 600`.
3. Recreate the gateway compose project so `komodo-mcp-ops` starts:
   ```sh
   docker compose -p komodo -f gateway/docker-compose.komodo.yml \
     --env-file gateway/core.env --env-file gateway/periphery.env up -d
   ```
4. Confirm `komodo-mcp-ops` advertises only `deploy_stack,get_stack,list_stacks,get_update,wait_for_update` and that `ALLOW_CONFIGURATION_EDIT`, `ALLOW_PRUNE`, and `ALLOW_TERMINAL` remain `false`.
5. In Rakazo, add the ops MCP server URL (`http://komodo-mcp-proxy:3001/mcp`) with the bearer token. Limit the connection to Stack Builder only. Set tool permissions: `deploy_stack` = Ask; read-only status tools = Default/Allow; block everything else. Connect the read-only endpoint only to Steward/Chief if desired.
6. Set the operations space Approvals to Ask/Customize. In organization policies, turn off Allow Never ask mode but keep Allow permanent approvals on, so saved Allow rules for read-only MCP status tools work without a card while risky tools stay on Ask/Block; never choose Always allow on a deploy card. Do not put deploy-capable bots on webhook/email/routine triggers.

## Current rollout status (2026-12-20)

Verified:
- **Homelab Ops** space contains Chief, Stack Builder, and Homelab Steward.
- Both Komodo MCP bridges (`komodo-mcp` read-only and `komodo-mcp-ops`) are live on the VPS and connected in Rakazo to the Homelab Ops space (verified on the previous public endpoints on 2026-12-20). The private-network cutover uses `http://komodo-mcp-proxy:3000/mcp` / `http://komodo-mcp-proxy:3001/mcp` (via the internal Host-header rewrite proxy); final connection-test confirmation is still pending.
- **Registry audit (2026-12-20):** Chief and Homelab Steward each see only the 12 `komodo-mcp-read-only` tools — no ops server, no deploy/mutation tool. Stack Builder sees `komodo-mcp-ops` (`deploy_stack`, `get_stack`, `list_stacks`, `get_update`, `wait_for_update`) plus the same 12 read-only tools. `deploy_stack` is the only mutation-capable tool in any bot's registry.
- Both Stack Builder and Homelab Steward also see the connected GitHub tools (47, including write tools) because Rakazo's GitHub integration is scoped per space, not per bot. Tak decided on 2026-12-20 to leave this as-is; for Steward that boundary is prompt-only.

Verified in the Rakazo UI by Tak (2026-12-20):
- Allow Never ask mode off; Allow permanent approvals on.
- Preview shows `deploy_stack` → **Ask** and a read-only status tool → **Allow** without a card; saved Allow list contains no deploy/write tools.

Verified (Tak confirmed 2026-12-20):
- Komodo service users are separate, non-admin, and scope-limited (read-only user Read-only; deploy user Read + Execute on allowed app Stacks only); API keys have no expiry or IP allowlist by design (accepted risk).
- Stack Builder uses the Team Computer only (bot Advanced → Computer: Own computer disabled). Homelab Ops has exactly three bots.
- GitHub token is fine-grained and limited to `CallMeTak/homelab`.
- GitHub rulesets `Protect main` (deletion, non-fast-forward, pull request required; no bypass) and `Protect feat/komodo history` (deletion, non-fast-forward) are active (configured 2026-12-20).

Not yet verified / unresolved:
- Rakazo Block rules for non-allowlisted MCP tools; GitHub write tools = **Ask** (or Block where not needed); shell/browser/computer rules.
- `gateway/` path protection: GitHub push rulesets with file path restrictions only work on private/internal repos, and this repo is public. Options: move `gateway/` to a separate private repo outside the fine-grained token scope, or make this repo private and add a push ruleset restricting `gateway/**/*`.

## Oversight

Homelab Steward runs a read-only daily check (08:00 America/New_York) over Git and read-only Komodo state (connected 2026-12-20). Reports stay concise: actionable findings with proposed next steps, or a single all-clear line. Steward messages Stack Builder with proposed changes; Stack Builder edits Git and asks Tak before deploying.

If read-only Komodo MCP is unavailable, Steward must state that status is unavailable rather than guessing.

## Deferred observability

Not built yet: ntfy, Gatus, Komodo alerting, Loki, and Grafana. Keep raw logs and Grafana/Loki human-only on the tailnet when added; agents get health/state summaries, not raw logs. See issue #1.
