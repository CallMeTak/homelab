# <service>

| | |
|---|---|
| Deploy | Swarm stack `<name>` via Komodo (repo path `apps/<name>`) |
| Swarm services | e.g. `app` (+ `postgresql`) |
| Public route | `caddy*` labels in `deploy.labels` (`caddy=<name>.callmetak.com`, `caddy.reverse_proxy={{upstreams <port>}}`) — caddy-docker-proxy turns them into the Caddy site block; no Caddyfile edit |
| Placement | `node.labels.storage == true` (unRAID) |
| Ports | none published; Swarm service name + container port |
| Volumes | e.g. `/mnt/user/appdata/<name>:/data` |
| Env | list names in `.env.example`; values live in Komodo stack env |
| Data | where the data lives and its backup |
| Owner | Tak |

Notes:
