# Komodo notes

- Core: `gateway/docker-compose.komodo.yml` on the VPS, UI tailnet-only (`tailscale serve`).
- Periphery: one per node (VPS, unRAID, RPi, laptop); agents dial Core over the tailnet.
- Stacks are registered against `apps/<name>/docker-compose.yml` in this repo.
- Resource Sync: the authoritative TOML is exported from the Komodo UI (configure a
  resource, use its export/copy-TOML action) and committed into this folder once you
  are ready to manage definitions as files. Do not hand-write the schema from memory —
  field names change between Komodo releases; check https://komo.do/docs/resources.
- Secrets: Komodo Variables for convenience; SOPS/age-encrypted files in the repo for
  anything real, handed to compose via a command wrapper. Never plaintext env in Git.
