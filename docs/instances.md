# Multi-instance server

`app/multi_main.py` runs several AgentOS apps in one server process. Each app (an *instance* here) is mounted at its own path and loads its own pack selection. All instances share one database.

- Entry point: `app/multi_main.py`
- Configuration: `app/config/instances.yaml` (override with `IAASSIST_INSTANCES_CONFIG`)

This is not a separate API container. To run several of those on one host, see [federation.md](federation.md#several-instances-on-one-host).

## Start it

With compose (profile `multi`, port 8100):

```bash
docker compose --profile multi up -d agentos-api-multi
```

On the host:

```bash
uv run uvicorn app.multi_main:app --host 0.0.0.0 --port 8100
```

## Routes

Each instance is mounted at its `mount_path`. The repo ships one:

- `/full`: every pack (`app/config/deployments/full.yaml`)

An instance serves agno's routes and ixora's own routes under its mount, for example `/full/agents` and `/full/connections`. A client uses the mount as its base URL.

The parent app adds three routes:

| Route | Returns |
|---|---|
| `GET /healthz` | `{"status": "ok", "instances_count": <n>}`, without a credential. The compose healthcheck uses it |
| `GET /instances` | Each instance's ID, name, mount path, selection file, and resolved packs and components. In token mode it needs a person's access JWT (`Authorization: Bearer`, from `POST <mount>/auth/token`); service-account tokens get 401 |
| `GET /` | A redirect to the default instance's mount, when `default_instance` is set and `redirect_root_to_default` is true |

## Configuration file

Top-level keys:

| Key | Required | Default | Meaning |
|---|---|---|---|
| `instances` | yes | | Non-empty list of instances |
| `default_instance` | no | | Instance `id` that `GET /` redirects to |
| `redirect_root_to_default` | no | `true` | Whether `GET /` redirects |

Each instance:

| Key | Required | Default | Meaning |
|---|---|---|---|
| `id` | yes | | Unique identifier |
| `name` | yes | | Display name passed to AgentOS |
| `mount_path` | yes | | Unique route prefix. A leading `/` is added if missing; `/` itself is refused |
| `deployment_config` | yes | | Pack selection file (see [deployment.md](deployment.md)) |
| `app_config` | no | `app/config/app.yaml` | UI quick prompts |
| `tracing` | no | `true` | agno tracing |
| `enable_mcp_server` | no | `true` | agno's MCP server at `<mount>/mcp`, named `ixora-<name>` (see [architecture.md](architecture.md#mcp-server)) |
| `a2a_interface` | no | `false` | agno's A2A interface |

`app/instances.py` refuses a missing file, a duplicate `id` or `mount_path`, an empty required field, and a `default_instance` that names no instance. The boot then stops.

## Auth and shared state

- Each instance has its own agno `AuthMiddleware`, `CallerMiddleware`, and run and definition guards. Route policies match paths relative to the mount, so one policy covers every instance.
- The parent app has CORS only; `/healthz` and `/` answer without a credential, and `/instances` checks a person's access JWT itself.
- A revoked service account is refused at once on the instance that revoked it, and within agno's 30-second verifier cache on the others.
- All instances share the database: principals, the vault, connections, bindings, sessions, memory and knowledge. Instances are routing boundaries, not tenants.
- `app.multi_main` never starts the schedule poller or the durable queue worker, and serves neither Company OS nor Ixora Assistant (the team `superagent`): `IXORA_SCHEDULER`, `IXORA_DURABLE_QUEUE` and `IXORA_COMPANY` apply to `app.main` only. Starlette does not run a mounted app's lifespan, which starts all three, and the shared database holds one Company and one jobs table. A background run on an instance runs in-process, as before the queue.

## Add an instance

1. Create a selection file, for example `app/config/deployments/security.yaml`.
2. Add an entry to `app/config/instances.yaml` with a unique `id` and `mount_path`.
3. Restart the server.
4. Check `GET /instances`.

To change what an instance loads, edit its selection file and restart.
