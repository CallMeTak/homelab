# Komodo notes

- Core: `gateway/docker-compose.komodo.yml` on the VPS, UI tailnet-only (`tailscale serve`).
- Periphery: one per node (VPS, unRAID, RPi, laptop); agents dial Core over the tailnet.
- **Swarm stacks**: for every app in `apps/<name>/`, create the Komodo Stack with the
  **Swarm** selected (manager node), pointing at `apps/<name>/docker-compose.yml`,
  and put the app's variables in the stack environment. `docker stack deploy`
  ignores `env_file` — only `${VAR}` interpolation from the stack env reaches the
  containers.
- Plain Docker stacks (non-public leftovers such as adguard on the RPi) use a
  server rather than the Swarm.
- Resource Sync: the authoritative TOML is exported from the Komodo UI (configure a
  resource, use its export/copy-TOML action) and committed into this folder once you
  are ready to manage definitions as files. Do not hand-write the schema from memory —
  field names change between Komodo releases; check https://komo.do/docs/resources.
- Secrets: Komodo Variables / stack env for convenience; SOPS/age-encrypted files
  in the repo for anything real. Never plaintext env in Git.
