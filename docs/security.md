# Security baseline

Working notes for the homelab security/observability hardening (RAK-2).

## Caddy Docker socket

`gateway/docker-compose.yml` runs `socket-proxy`
(`tecnativa/docker-socket-proxy`) on the internal `socket` network. Caddy talks
to it through `DOCKER_HOST=tcp://socket-proxy:2375`; Caddy no longer mounts
`/var/run/docker.sock`. Only the read endpoints caddy-docker-proxy uses are
allowed and `POST=0`. Verified 2026-12-21: `GET /services` → 200,
`POST /services` → 403. Commit `da44a2e`.

## Image pinning

Policy (adopted 2026-12-21):

- Repo-managed compose images must use an explicit version tag; no new `:latest`.
- High-risk/control-plane images additionally pin the multi-arch manifest digest
  as `image:tag@sha256:...` (the digest is the index/manifest-list digest, not a
  per-architecture digest). Never append a digest behind a variable tag that can
  be overridden with a different version.
- Updates arrive as reviewed PRs; never change a major version or digest blindly.
  Download the image and confirm the deploy before accepting.
- `.github/dependabot.yml` checks `docker-compose` under `/apps/*` + `/gateway`
  and `github-actions` on `feat/komodo` weekly (minor/patch grouped; majors
  separate). It only sees images Dependabot can parse.

Pinned to manifest digests on 2026-12-21 from the live service list: gateway
Caddy/socket-proxy/Postgres/Redis, Zipline/Postgres, AIOStreams
`v2.39.2`, Immich server/ML `v4.0.1` + database/redis, n8n `2.50.17` +
runners `1.111.0` + Redis `8.12.2`, Hermes/Firecrawl/SearXNG/RabbitMQ/Redis,
Homepage `v2.10.0`, and the retired FireShare/Jellyfin/SABnzbd/Seerr stacks
(pinned to their final tags so scans stay reproducible).

All images in the scanned compose set (`apps/*/docker-compose.yml` and
`gateway/docker-compose.yml`) now use explicit tags plus manifest digests
(Authentik was moved off the overridable `AUTHENTIK_VERSION` variable to
`2026.11.1`).

Remaining gaps: `gateway/docker-compose.komodo.yml` is not used by the current
UI-managed Komodo setup and is outside the scan workflow. `n8n` is pinned to
`2.50.17` while its separate task-runners service remains pinned at `1.111.0`;
align the runners deliberately after checking n8n runner compatibility.

## SBOM, image, and repository scanning

All security findings go to the repository **Security** tab (Code scanning and
Dependabot alerts). Because this repository is public, Actions logs, step
summaries, and workflow artifacts do not publish CVE details: intermediate
vulnerability files and SARIF artifacts are deleted at the end of each run.

### Container image scan (`.github/workflows/container-security.yml`)

Runs weekly (Monday 09:23 UTC), on pushes/PRs to `feat/komodo` that touch
scanned compose files, and on manual `workflow_dispatch`.

- `scripts/security-scan-images.py` enumerates images from
  `apps/*/docker-compose.yml`, `gateway/docker-compose.yml`, and
  `infra/rakazo/docker-compose.images.yml` (using `infra/rakazo/.env.example`
  for pinned app/computer tags). It assigns `linux/arm64` to VPS stacks and
  `linux/amd64` to unRAID stacks.
- `aquasecurity/setup-trivy` installs pinned Trivy `v0.77.0`; each image is
  scanned remotely for its target platform.
- Each image uploads a CycloneDX SBOM artifact (`sbom-<id>`, 90-day retention)
  ready for future Dependency-Track ingestion.
- The `report` job (never run on PRs) merges all per-image SARIF files with
  `scripts/security-merge-sarif.py`, uploads one SARIF run to Code scanning
  under category `container-images`, and deletes the temporary `vuln-*`
  artifacts.
- Report-only: the workflow stays green with findings and fails only when a
  scan is missing.

### Repository and self-built image scan (`.github/workflows/repo-security.yml`)

Runs on pushes/PRs to `feat/komodo`, weekly (Monday 09:41 UTC), and on manual
`workflow_dispatch`.

- `trivy-fs`: scans lockfiles (`uv.lock`, `requirements.txt`), Dockerfiles, and
  repository files for vulnerabilities, secrets, and misconfigurations. PR gate:
  fails on fixable CRITICAL vulnerabilities in lockfiles.
- `build-scan`: builds `apps/pixieset-mcp` and `gateway/komodo-secret-mcp`
  locally (no push) and scans each image with Trivy. PR gate: fails on fixable
  CRITICAL vulnerabilities.
- `zizmor`: audits `.github/workflows/*` with pinned `zizmor` `1.34.0`. PR gate:
  fails on high-severity findings.
- `tests`: runs unit tests for `pixieset-mcp` (`uv sync --frozen`) and
  `komodo-secret-mcp` (`--require-hashes`).
- `upload` (never run on PRs): uploads SARIF results to Code scanning under
  categories `trivy-fs`, `build-pixieset-mcp`, `build-komodo-secret-mcp`, and
  `zizmor`, then deletes the temporary `sarif-*` artifacts.

### GitHub-native scanning and updates

- Default branch is `feat/komodo` (protected by ruleset) so scheduled workflows,
  Dependabot, and CodeQL run against the active homelab configuration.
- `.github/dependabot.yml` checks `docker-compose`, `docker`, `uv`, `pip`, and
  `github-actions` weekly with a 7-day release cooldown on version updates
  (security updates ignore cooldown).
- GitHub CodeQL default setup, Dependabot alerts/security updates, and Secret
  scanning with push protection are enabled.

### Triage runbook

1. Check the **Security** tiles on Homepage (`home.callmetak.com`) or open
   GitHub → **Security** → **Code scanning** / **Dependabot**.
2. If a fixed version exists: review and merge the Dependabot PR (or update the
   image digest / lockfile in a PR), then deploy via Komodo.
3. If no fix exists and the service is not exposed: dismiss the alert in the
   Security tab as "Won't fix" with a short reason.
4. If a PR gate blocks on an accepted risk: add an entry to `.trivyignore.yaml`
   with `id`, `statement`, and `expired_at` (maximum 90 days out).

### Not covered yet

- Host-level OS/package and runtime container scanning on unRAID and the Oracle
  VPS (planned in the dashboard roadmap: Dependency-Track, Wazuh, CrowdSec).
- `gateway/docker-compose.komodo.yml` (UI-managed Komodo setup).
