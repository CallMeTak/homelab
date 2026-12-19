# <service>

| | |
|---|---|
| Deploy | Swarm stack `<name>` via Komodo (repo path `apps/<name>`) |
| Swarm services | e.g. `app` (+ `postgresql`) |
| Caddy upstream | e.g. `app:3000` on `overlay_network` (hostname in `gateway/Caddyfile`) |
| Placement | `node.labels.storage == true` (unRAID) |
| Ports | none published; Swarm service name + container port |
| Volumes | e.g. `/mnt/user/appdata/<name>:/data` |
| Env | list names in `.env.example`; values live in Komodo stack env |
| Data | where the data lives and its backup |
| Owner | Tak |

Notes:
