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

## SBOM + image vulnerability scanning

Workflow: `.github/workflows/container-security.yml` (weekly Monday 09:23 UTC,
on relevant pushes, and manual `workflow_dispatch`).

- `scripts/security-scan-images.py` enumerates images from
  `apps/*/docker-compose.yml` + `gateway/docker-compose.yml`, resolves
  `${VAR:-default}`, and assigns `linux/arm64` to gateway/hermes/homepage and
  `linux/amd64` to the other unRAID apps.
- `aquasecurity/setup-trivy` installs pinned Trivy `v0.77.0`; each image is
  scanned remotely for its platform.
- Per image artifact `security-<id>` (90 days): CycloneDX SBOM
  (`*.cdx.json`) and a HIGH/CRITICAL, fixed-only vulnerability JSON
  (`*.vuln.json`).
- Consolidated report: the `report` job downloads all scan artifacts and runs
  `scripts/security-summarize.py`, then publishes:
  - `reports/security-report.md` and `reports/security-report.json` on the
    `security-reports` branch (stable public link:
    `https://github.com/CallMeTak/homelab/blob/security-reports/reports/security-report.md`)
  - the same Markdown in the workflow run summary
  - a `security-report` workflow artifact (90 days)
- Report-only for now (workflow stays green with findings); triage findings by
  updating the image pin in a PR. Add a `.trivyignore` entry only with a date
  and reason once that process is needed.
- Not covered yet: locally built `gateway/komodo-secret-mcp`, vendored
  `infra/rakazo` image overrides, and host-level Trivy config/secret scans.
