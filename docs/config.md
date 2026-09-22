# Configuration Reference

Single source of truth for every environment variable Ixora reads.

Ixora runs in three deployment contexts, each with its own env file:

| Context | Env file | How it's loaded |
|---|---|---|
| **Local Docker Compose** | `.env` (in repo root) | `docker compose` auto-loads it |
| **Railway** | `.env.railway` (in repo root, gitignored) | `scripts/railway_env.sh` pushes it to Railway |
| **ixora-cli** | `~/.ixora/.env` | `docker compose --env-file ~/.ixora/.env` via `ixora.sh` |

`example.env` is the canonical template for local dev. Railway uses `example.env.railway`. The ixora-cli writes `~/.ixora/.env` programmatically during `ixora stack install`.

Each table row declares **Contexts**: `local` (local Docker Compose), `railway` (Railway), `cli` (ixora-cli). A variable without a context tag is not read in that environment.

> Jump to: [Env Var Reference](#env-var-reference) · [Deployment Contexts](#deployment-contexts) · [ixora-cli-only Variables](#ixora-cli-only-variables) · [Troubleshooting](#troubleshooting)

---

## Env Var Reference

### AI Model Keys

At least one provider key is required.

| Variable | Default | Contexts | Description | Example | Consumed by |
|---|---|---|---|---|---|
| `ANTHROPIC_API_KEY` | **required** | local · railway · cli | API key for Anthropic Claude. Default agent and team models both resolve to Claude. | `sk-ant-api03-...` | Agno model factory (`anthropic:*`) |
| `OPENAI_API_KEY` | — | local · railway · cli | Passed through to OpenAI SDKs. Leave blank when pointing `IXORA_OPENAI_BASE_URL` at a local endpoint with no auth. Embeddings (`OpenAIEmbedder`) always hit `api.openai.com` regardless. | `sk-...` | OpenAI SDK, `OpenAIEmbedder` |
| `GOOGLE_API_KEY` | — | local · railway · cli | Only required if using `google:*` models. | `AIza...` | Agno model factory (`google:*`) |

### Model Selection

| Variable | Default | Contexts | Description | Example | Consumed by |
|---|---|---|---|---|---|
| `IXORA_AGENT_MODEL` | `anthropic:claude-sonnet-4-6` | local · railway · cli | Main model used by standalone agents. Overrideable per agent via `agent_models.yaml`. Format: `<provider>:<model-name>`. | `anthropic:claude-sonnet-4-6` | Agno model factory |
| `IXORA_TEAM_MODEL` | — (inherits `IXORA_AGENT_MODEL`) | local · railway · cli | Model for team-member variants (`Agent.deep_copy()` with swapped model). Inherits `IXORA_AGENT_MODEL` when unset. | `anthropic:claude-haiku-4-5` | Team member construction |
| `IXORA_LEADER_MODEL` | — (inherits `IXORA_AGENT_MODEL`) | local · railway · cli | Model for team leaders. Inherits `IXORA_AGENT_MODEL` when unset. | `anthropic:claude-opus-4-1` | Team leader construction |
| `IXORA_MODELS` | — | local · cli | Comma-separated `provider:model-id` catalog entries (managed by `ixora stack models add`). Registered into the Agno Registry at startup so they appear in ixora's own `GET /models` (agno's upstream equivalent, `GET /config` → `available_models`, lists only top-level agent and team models) and resolve for DB-backed components. Malformed entries are logged and skipped. | `openai:gpt-4o,anthropic:claude-opus-4-6` | `registry/models.py` |
| `IXORA_ENDPOINTS` | — | local · cli | JSON map of named OpenAI-compatible endpoints (managed by `ixora stack models endpoint add`). Each name becomes a model-id prefix: `vllm:llama-3.1-8b` routes to the `vllm` entry's `base_url`. `api_key_var` names a flat env key holding the bearer token (optional — omit for no-auth endpoints); secrets are never embedded in the JSON. Malformed entries are logged and dropped, never fatal. Supersedes `IXORA_OPENAI_BASE_URL`. | `{"vllm":{"base_url":"http://host.docker.internal:8000/v1","api_key_var":"IXORA_EP_VLLM_API_KEY"}}` | `config/models.py`, `agents/base.py` |
| `IXORA_EP_<NAME>_API_KEY` | — | local · cli | Bearer token for the endpoint whose `api_key_var` names this key (convention: `IXORA_EP_<NAME>_API_KEY`). Kept as a flat key so rotation is a one-key edit and `IXORA_ENDPOINTS` stays secret-free. | `sk-local-token` | `agents/base.py` |
| `IXORA_CONTEXT_PROVIDER_MODEL` | — (inherits the calling agent's model) | local · railway · cli | Model used by every `ContextProvider`'s internal sub-agent (e.g. `WebContextProvider`). When unset, each provider's sub-agent inherits the model of the agent that called it. Set this to pin every provider to one model — typically a cheaper one (Haiku) for cost. Also configurable per-deployment via `defaults.context_provider_model` in `agent_models.yaml`. | `anthropic:claude-haiku-4-5` | `agents/utils/web_context.py`, `agents/config.py` |
| `IXORA_LEARNING_MODEL` | — (falls back to `IXORA_AGENT_MODEL`) | local · railway · cli | Optional override for the LLM used by every enabled learning store (`entity_memory`, `session_context`, `user_profile`, `user_memory`, `learned_knowledge`, `decision_log`) during extraction. Set this to a cheap model to keep the agent's primary model untouched while shrinking the post-run extraction cost. Unset, the shared `ixora` machine uses the platform default model — declared on the machine itself, so the first component to run never binds its own model into it. Also configurable per-deployment via `defaults.learning_model` in `agent_models.yaml`. | `anthropic:claude-haiku-4-5` | `learning/factory.py`, `agents/config.py` |
| `IXORA_MODEL_PROVIDER` | — | local · railway · cli | **Deprecated** (CLI-side sentinel for the legacy single-endpoint mode; migrate with `ixora stack models migrate`). | `openai-compatible` | ixora-cli |
| `IXORA_OPENAI_BASE_URL` | — | local · railway · cli | **Deprecated** legacy single-endpoint mode: routes every `openai:*` model to this base URL. Named `IXORA_ENDPOINTS` entries take precedence per prefix. Kept working (with a startup deprecation warning) while released configs migrate. | `http://host.docker.internal:8000/v1` | `agents/base.py` |

See [`architecture.md`](architecture.md#model-configuration) for per-agent override details.

### IBM i (Mapepire)

The API opens IBM i jobs itself over the Mapepire WebSocket protocol; there is no MCP container. In single-user mode (`MCP_AUTH_MODE=none`) every tool call uses the `DB2i_*` values below; in multi-user mode the caller's registered connection replaces them per request.

| Variable | Default | Contexts | Description | Example | Consumed by |
|---|---|---|---|---|---|
| `DB2i_HOST` | **required** (single-user) | local · railway | IBM i hostname. The ixora-cli does **not** write this host-side — it passes `SYSTEM_<ID>_HOST` to that system's api container as `DB2i_HOST` at runtime. | `pub400.com` | `agents/tools/ibmi/backends/mapepire.py` (`resolve_server`) |
| `DB2i_USER` | **required** (single-user) | local · railway | IBM i user profile. Same ixora-cli note as above. | `MYUSER` | `agents/tools/ibmi/backends/mapepire.py` (`resolve_server`) |
| `DB2i_PASS` | **required** (single-user) | local · railway | IBM i password. Same ixora-cli note as above. | `********` | `agents/tools/ibmi/backends/mapepire.py` (`resolve_server`) |
| `DB2_PORT` | `8076` | local · railway | Mapepire port on the IBM i host. The compose template defaults to `8076` per system. | `8076` | `agents/tools/ibmi/backends/mapepire.py` (`resolve_server`) |
| `DB2i_JDBC_OPTIONS` | `access=read call` | local · railway | JDBC properties (`key=value;...`) applied to every IBM i job the API opens. `access=read call` is the read-only floor: the JDBC driver refuses writes (SQLSTATE 42505), and the toolkit additionally rejects non-query statements and `FINAL`/`NEW`/`OLD TABLE (...)` data-change references (which the driver classifies as queries) before they leave the process (`require_read_only_sql`). `access=all` opens writes and switches that gate off; HITL confirmation still applies. If the value has no `access` key, `access=read call` is added, so adding an unrelated option (for example `naming=sql`) never silently re-enables writes. | `access=all` | `config/tools.py`, `agents/tools/ibmi/backends/mapepire.py` |
| `IBMI_MAX_ROWS` | `1000` | local · railway | Row ceiling for ad-hoc SQL and YAML tools. Results past it are truncated and flagged in the envelope's `meta`. Catalog listings page at 100 in SQL; DDL generation uses its own cap. | `5000` | `config/tools.py`, `agents/tools/ibmi/backends/mapepire.py` |
| `MAPEPIRE_POOL_MAX_SIZE` | `8` | local · railway | Jobs per in-process Mapepire pool (one pool per credential / connection). Fixed when the pool is first created. Checkout is LIFO, so sequential traffic stays on one hot job and idle jobs age out. | `4` | `config/tools.py`, `mapepire/pool.py` |
| `MAPEPIRE_POOL_MIN_IDLE` | `1` | local · railway | Idle jobs the sweeper always keeps, and the number of jobs the stack connection's pool opens in the background at boot (so the first request skips the ~1 s TLS + JDBC job open). `0` disables warm-up and lets a pool drain to zero. | `2` | `config/tools.py`, `mapepire/pool.py`, `app/factory.py` (lifespan) |
| `MAPEPIRE_POOL_IDLE_TIMEOUT_SECONDS` | `300` | local · railway | An idle IBM i job older than this is closed by the background sweeper; the sweeper keeps `MAPEPIRE_POOL_MIN_IDLE` jobs open, so a pool only drains to zero when that is `0`; jobs reopen lazily. | `600` | `config/tools.py`, `mapepire/pool.py`, `app/factory.py` (lifespan) |
| `MAPEPIRE_MAX_POOLS` | `32` | local · railway | Cap on pools the process keeps (multi-user mode opens one per connection). On overflow the least-recently-used pool with no job in use is evicted; a busy pool is never evicted. | `64` | `config/tools.py`, `mapepire/pool.py` |
| `MCP_TOOL_TIMEOUT_SECONDS` | `30` | local · railway | Per-request Mapepire deadline for every IBM i tool call (applied per call, so changing it never requires a new pool; each result page gets its own). Keeps its historical name; defined as `ibmi_tool_timeout_seconds` on `config/tools.py`. Applies to every toolkit-backed agent, including the IBM i Studio Agent. | `60` | `config/tools.py`, `agents/tools/ibmi/backends/mapepire.py` |

### Agent Feature Flags

Defined in `config/features.py` and read by the component loader (`app/packs/` via `app/factory.py`) at startup. Flipping either requires `docker compose restart agentos-api`.

| Variable | Default | Contexts | Description | Example | Consumed by |
|---|---|---|---|---|---|
| `IXORA_ENABLE_BUILDER` | `true` | local · cli · railway | Enables the IBM i Studio Agent meta-agent that can draft new agents at runtime. Defaults to `true` in `config/features.py`. Set to `false` to opt out. | `false` | `config/features.py`, `app/packs/` |
| `IXORA_SCHEDULER` | `false` | local · cli · railway | Starts the AgentOS cron scheduler poller so `ixora schedules` fire on cadence. Defaults to `false` in `config/features.py`; set to `true` to enable the background poller. Single-instance `app.main` only. Works with `AUTH_ENABLED=true`: the poller's loopback call authenticates with agno's internal service token and the fired run is attributed to the schedule's creator (see `auth/README.md` → Scheduled Runs). | `true` | `app/main.py` → `app/factory.py` |
| `IXORA_SCHEDULER_BASE_URL` | `http://127.0.0.1:8000` | local · cli · railway | Loopback base URL the scheduler uses to dispatch a due schedule to this server's own API. Must point at the **internal** uvicorn port (8000), not the host-published port. Correct as-is for local and remote deploys. | `http://127.0.0.1:8000` | `app/main.py` → `app/factory.py` |

### Database

Defaults work out of the box with Docker Compose. Override only if you change the `agentos-db` service.

| Variable | Default | Contexts | Description | Example | Consumed by |
|---|---|---|---|---|---|
| `DB_USER` | `ai` | local · railway · cli | Postgres user for `agentos-db`. | `ai` | `agentos-db`, agentos-api |
| `DB_PASS` | `ai` | local · railway · cli | Postgres password. | `ai` | `agentos-db`, agentos-api |
| `DB_DATABASE` | `ai` | local · railway · cli | Postgres database name. | `ai` | `agentos-db`, agentos-api |
| `DB_HOST` | `agentos-db` | railway · cli | Override only when running api outside Docker against a remote Postgres. | `agentos-db` | agentos-api connection string |
| `DB_PORT` | `5432` | railway · cli | Postgres port. | `5432` | agentos-api connection string |
| `WAIT_FOR_DB` | unset (no wait); `compose.yaml`, the Railway scripts, and every CLI-generated stack set `True` | local · railway · cli | When `true`, the entrypoint blocks until Postgres at `DB_HOST:DB_PORT` accepts connections (a libpq ping, same as `pg_isready` — no credentials needed) before starting the API, and exits non-zero after 300 s rather than boot against a missing database. | `True` | `scripts/entrypoint.sh`, `scripts/entrypoint.railway.sh` → `scripts/wait_for_db.py` |

### Authentication

Off by default for local dev. See [`auth/README.md`](../auth/README.md) for full multi-user setup.

| Variable | Default | Contexts | Description | Example | Consumed by |
|---|---|---|---|---|---|
| `AUTH_ENABLED` | unset (disabled) | local · railway | Set to `true` to require API keys for all requests. Must be `true` for multi-user IBM i auth. | `true` | `auth/middleware.py` |
| `AUTH_MASTER_KEY` | **required** when `AUTH_ENABLED=true` | local · railway | Master API key prefix. Used to bootstrap additional keys. | `ixr_...` | `auth/middleware.py` |
| `AUTH_RATE_LIMIT` | `100/60` | local · railway | In-memory sliding-window rate limit as `<requests>/<seconds>`. Resets on container restart — abuse prevention, not a security guarantee. | `100/60` | `auth/rate_limit.py` |
| `OS_SECURITY_KEY` | — (legacy) | local · railway | Legacy single-token auth. API keys take precedence if both are set. | — | `auth/middleware.py` |

### Multi-User IBM i Auth

Requires `AUTH_ENABLED=true`. Run `uv run setup-auth` to generate `AUTH_ENCRYPTION_KEY` and `AUTH_MASTER_KEY`. There is no token exchange and no RSA key material: the middleware decrypts the caller's stored connection and hands it to the in-process Mapepire backend through context variables.

| Variable | Default | Contexts | Description | Example | Consumed by |
|---|---|---|---|---|---|
| `MCP_AUTH_MODE` | `none` | local · railway | `none`: every tool call uses the shared `DB2i_*` env credentials. `ibmi`: the middleware resolves the caller's connection row per request (`system_connections`), decrypts it, and sets the `mcp_ibmi_credentials` / `mcp_connection_id` context variables the Mapepire backend reads; pools are keyed by connection id. The name is historical. ixora-cli pins this to `none` — it does per-system isolation at the container level instead. | `ibmi` | `auth/middleware.py`, `auth/context.py`, `agents/tools/ibmi/backends/mapepire.py` |
| `AUTH_ENCRYPTION_KEY` | **required** when `MCP_AUTH_MODE=ibmi` | local · railway | Fernet key for encrypting stored connection credentials. Generated by `setup-auth`. | generated | `auth/encryption.py`, `auth/connections.py` |

### Runtime & Observability

| Variable | Default | Contexts | Description | Example | Consumed by |
|---|---|---|---|---|---|
| `LOG_LEVEL` | `INFO` | local · railway | Controls Agno, team/workflow, and uvicorn log levels. On Railway the API is pinned to `ERROR` by default via `scripts/railway_up.sh` — override as needed. | `INFO` | `app/factory.py`, uvicorn |
| `UVICORN_RELOAD` | `false` (plain uvicorn worker) | local | Set to `1` to run the dev-compose API under `uvicorn --reload`. Off by default: the reload supervisor never notices a dead worker, so an OOM-killed worker leaves the port bound with `/health` hanging and `restart:` never fires (#262); a plain worker exits on crash and restarts. uvicorn's own CLI reads this from the environment as a boolean (`1`/`true`/`yes` on; `0`/`false`/`no` or unset off; anything else refuses to boot), so compose only passes it through. Turning it on also sets `WATCHFILES_FORCE_POLLING` (next row). | `1` | `compose.yaml` → `agentos-api`, `agentos-api-multi` environment → uvicorn CLI |
| `WATCHFILES_FORCE_POLLING` | `true` while `UVICORN_RELOAD` is set, otherwise unset (watchfiles picks inotify) | local | Makes uvicorn's reload watcher poll the `/app` tree (every 300 ms) instead of waiting for inotify events. Needed on a Podman machine, where the `/app` bind mount is virtiofs and emits no inotify events, so the default watcher never fires (#271). Set to `false` in `.env` to keep the event-driven watcher where it works (Docker Desktop). Inert while reload is off. Each poll stats every file under `/app`, including a `.venv` or `carbon-ui/node_modules` in the checkout — roughly half a core while idle for a 30k-file checkout; `WATCHFILES_POLL_DELAY_MS` (default `300`) slows it down. | `false` | `compose.yaml` → `agentos-api`, `agentos-api-multi` environment → `watchfiles` (uvicorn reload supervisor) |
| `CORS_ORIGINS` | `*` | local · railway · cli | Comma-separated allowlist for the agentos-api FastAPI CORS middleware. The default `*` echoes any requesting origin with credentials enabled, so local UIs (any host/port) and os.agno.com work without configuration. An explicit list locks the API down to exactly those origins and must include every UI origin you use — only `app/main.py` additionally merges in Agno's default origins; `app/multi_main.py` serves the list as-is. | `https://os.agno.com,https://ui.example.com` | `app/cors.py` via `app/main.py`, `app/multi_main.py` |
| `PRINT_ENV_ON_LOAD` | `false` | local | When `true`, the API entrypoint prints the container environment at boot as a one-off configuration check. Values of any variable whose name contains `KEY`, `TOKEN`, `PASS`, `SECRET`, or `URL` (case-insensitive) print as `********`; everything else prints as-is. Off by default because the dump lands in `docker logs`, which reaches a far wider audience than `.env`. Not read by the Railway entrypoint; `ixora-cli` stacks hard-code it off. Not in `example.env` because that file is generated from the typed Python config and this knob is consumed only by the shell entrypoint. | `true` | `scripts/entrypoint.sh` |

### Optional Integrations

| Variable | Default | Contexts | Description | Example | Consumed by |
|---|---|---|---|---|---|
| `PARALLEL_API_KEY` | — | local · railway · cli | Bearer token for the Parallel.ai web-search MCP (used by every agent's `query_web` sub-agent). Optional — when unset, the backend falls back to the keyless rate-limited endpoint. | `pk_...` | `agents/utils/web_context.py` |
| `SLACK_TOKEN` | — | local · railway | Slack bot token (`xoxb-*`). Enables Slack tools for agents. | `xoxb-...` | Slack tools |
| `RAG_API_URL` | `http://rag-api:8000` (Docker default) · `http://localhost:8003` (local CLI dev) | local · railway | Base URL of the RAG documentation retrieval service. Override in `.env` to point at a remote endpoint (e.g. a hosted RAG API) and skip running `opensearch`/`rag-api` locally. | `https://ixora-rag-api.up.railway.app` | RAG tools |
| `RAG_API_TIMEOUT` | `120` | local · railway | RAG request timeout in seconds. | `120` | RAG tools |

---

## Deployment Contexts

### Local Docker Compose

**Env file**: `.env` in the repo root.

**Setup**:
```bash
cp example.env .env
# Edit .env — at minimum set ANTHROPIC_API_KEY and DB2i_{HOST,USER,PASS}
docker compose up -d
```

**Minimum required**:
- `ANTHROPIC_API_KEY` (or another provider key)
- `DB2i_HOST`, `DB2i_USER`, `DB2i_PASS` (single-user mode)

**After editing**: `docker compose restart agentos-api` to pick up changes. See [`docker-guide.md`](docker-guide.md).

---

### Railway

**Env file**: `.env.railway` (gitignored). Template: `example.env.railway`.

**Setup**:
```bash
cp example.env.railway .env.railway
# Edit .env.railway
./scripts/railway_env.sh   # pushes env to Railway
./scripts/railway_up.sh    # first-time deploy
```

**Redeploy**: `./scripts/railway_redeploy.sh api`

**Full guide**: [`railway.md`](railway.md).

---

### ixora-cli

**Env file**: `~/.ixora/.env` (written by `ixora stack install`, never edit by hand for credentials — use `ixora stack config`).

**Also writes**:
- `~/.ixora/ixora-systems.yaml` — per-system metadata for multi-system deployments
- `~/.ixora/docker-compose.yml` — generated compose file

**Credential shape**: the CLI stores IBM i credentials as `SYSTEM_<ID>_HOST/USER/PASS/PORT` keys and passes them to that system's api container as `DB2i_*` at runtime. The canonical default system uses `SYSTEM_DEFAULT_*`. Host-side `DB2i_*` keys are **not** written (removed in a recent credential dedup refactor — they're container-side only).

**How it runs**: `ixora.sh` invokes `docker compose --env-file ~/.ixora/.env -f ~/.ixora/docker-compose.yml up`. The compose template at `ixora-cli/src/lib/templates/multi-compose.ts` defines which env vars are passed through to the api container.

**To add a new passthrough env var**: edit `multi-compose.ts` (add a line like `NEW_VAR: ${NEW_VAR:-default}`), add the key to the managed list in `src/lib/env.ts`, update `templates.test.ts`, and bump the CLI version.

---

## ixora-cli-only Variables

These are written to `~/.ixora/.env` by `ixora stack install` and are **not** used by the repo-based local Docker or Railway deployments.

| Variable | Description | Example | Consumed by |
|---|---|---|---|
| `IXORA_PROFILE` | Deployment profile selected at install time (`single` or `multi`). | `multi` | `ixora.sh`, `ixora stack config` |
| `IXORA_VERSION` | Pinned image tag for `ghcr.io/ibmi-agi/ixora-*` images. | `v0.4.5` | generated `docker-compose.yml` |
| `IXORA_PREVIOUS_VERSION` | Rollback target. Updated on every `ixora stack upgrade`. | `v0.4.4` | `ixora stack upgrade` |
| `SYSTEM_<ID>_AGENTOS_KEY` | Optional AgentOS API key per system. Empty/absent → unauthenticated (local default). Read by `ixora <runtime>` commands when targeting that system. | `SYSTEM_DEFAULT_AGENTOS_KEY=...` | ported agno-cli runtime commands |
| `SYSTEM_<ID>_HOST` | Per-system IBM i hostname. `<ID>` is the uppercased system id from `ixora-systems.yaml`. Passed to that system's api container as `DB2i_HOST` at runtime. | `SYSTEM_DEFAULT_HOST=pub400.com` | multi-compose template, api container |
| `SYSTEM_<ID>_USER` | Per-system IBM i user profile. Passed as `DB2i_USER`. | `SYSTEM_DEFAULT_USER=MYUSER` | multi-compose template, api container |
| `SYSTEM_<ID>_PASS` | Per-system IBM i password. Passed as `DB2i_PASS`. | `SYSTEM_DEFAULT_PASS=...` | multi-compose template, api container |
| `SYSTEM_<ID>_PORT` | Per-system Mapepire port. Passed as `DB2_PORT`. | `SYSTEM_DEFAULT_PORT=8076` | multi-compose template, api container |
| `IXORA_SYSTEM_ID` | Set by the compose template per-api-container so the api knows which system it's serving. Managed by the CLI — not user-configured. | `default` | agentos-api |
| `IXORA_SYSTEM_NAME` | Human-readable system name from `ixora-systems.yaml`. Also managed by the CLI. | `Production` | agentos-api |

---

## Troubleshooting

### My env var isn't being picked up
- **Local Docker**: you edited `.env` but didn't restart — run `docker compose restart agentos-api`. Uvicorn reload is unreliable for new env vars.
- **ixora-cli**: you edited `~/.ixora/.env` directly, but the var isn't in the compose template's env block — it won't reach the container. Add it to `multi-compose.ts`.
- **Railway**: you edited `.env.railway` but didn't run `scripts/railway_env.sh` — Railway won't see the change until you sync.

### Where does ixora-cli write credentials?
- Credentials: `~/.ixora/.env` as `SYSTEM_<ID>_*` keys.
- System metadata (name, id, profile): `~/.ixora/ixora-systems.yaml`.
- Never edit `~/.ixora/.env` for credentials by hand — use `ixora stack config` so the systems yaml stays in sync.

### How to add a new passthrough env var to compose
1. Add the declaration to `ixora-cli/src/lib/templates/multi-compose.ts` under the `api` service environment block: `NEW_VAR: ${NEW_VAR:-default}`.
2. Add the key to the managed list in `ixora-cli/src/lib/env.ts` (so it survives `env.ts` rewrites).
3. Update `ixora-cli/tests/templates.test.ts` to assert the new line.
4. For local Docker, add the var to `example.env` in this repo.
5. For Railway, add it to `example.env.railway`.
6. Document it in this file.

### Single-user mode vs multi-user mode
- **Single-user** (`MCP_AUTH_MODE=none`, the default): all agents share one `DB2i_*` credential set. Simplest to run, everyone sees the same IBM i.
- **Multi-user** (`MCP_AUTH_MODE=ibmi`): requires `AUTH_ENABLED=true` and `AUTH_ENCRYPTION_KEY`. Each API key maps to its own IBM i connection, and the API opens that connection's job per request. See [`auth/README.md`](../auth/README.md).
- **ixora-cli multi-system**: a different axis — one api container per IBM i, each with its own `DB2i_*` baked in from `SYSTEM_<ID>_*`. Auth stays in single-user mode inside each container.
