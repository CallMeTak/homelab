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

Pinned to manifest digests on 2026-12-21: Caddy, socket-proxy, Zipline,
Postgres (Zipline + gateway), Redis 7 (gateway), n8n runners, Hermes/Homepage
images, Immich database/redis, etc.

Still unpinned (needs a version decision from the running service, not a blind
bump): AIOStreams, FireShare, Immich server/ML (`IMMICH_VERSION=release`),
Jellyfin, n8n, n8n Redis, SABnzbd, Jellyseerr, and the Authentik variable tag
(`AUTHENTIK_VERSION` defaults to 2026.11.1; digest can be added once the
variable is removed or pinned).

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
  (`*.cdx.json`) and a HIGH/CRITICAL, fixed-only vulnerability table
  (`*.vuln.txt`).
- Report-only for now (workflow stays green with findings); triage findings by
  updating the image pin in a PR. Add a `.trivyignore` entry only with a date
  and reason once that process is needed.
- Not covered yet: locally built `gateway/komodo-secret-mcp`, vendored
  `infra/rakazo` image overrides, and host-level Trivy config/secret scans.
