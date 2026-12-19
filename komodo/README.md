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
- Resource Sync: `komodo/stacks.toml` declares every `apps/<name>` Swarm Stack
  (branch `feat/komodo`, swarm `homelab-swarm`, `deploy = false` until you deploy
  each app from the UI). Create one Komodo Resource Sync pointing at that file;
  secrets are `[[VARIABLE]]` references to Komodo Variables (Settings → Variables,
  mark secret). Schema: https://komo.do/docs/automate/sync-resources
- Secrets: Komodo Variables / stack env for convenience; SOPS/age-encrypted files
  in the repo for anything real. Never plaintext env in Git.
