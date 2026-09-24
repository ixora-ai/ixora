# Configuration reference

Every environment variable the API reads, and how a model is chosen.

- Typed settings live in `config/*.py` and are read once at startup (`config.settings`). `example.env` is generated from them: after you change a field, run `make sync-env`.
- A few variables are read by compose, the container entrypoint or uvicorn instead. Their rows say so.
- IBM i host, user and password are never environment variables. Store them with `ixora connections add`.

## Where settings come from

| Deployment | File | How it reaches the API |
|---|---|---|
| Repo compose stack | `.env` in the repo root (copy `example.env`) | `env_file: .env`. `compose.yaml` also sets some variables itself |
| Stack installed by the ixora CLI | `~/.ixora/.env` | Regenerated into `~/.ixora/api.env` on every start. See [ixora CLI stacks](#ixora-cli-stacks) |
| Railway | `.env.railway` (template `example.env.railway`) | `scripts/railway_env.sh`. Internal testing only; see [railway.md](railway.md) |

Instance secrets stored in the vault (`ixora secrets set ANTHROPIC_API_KEY`) are exported at boot when the variable is unset or empty. An explicit environment value wins. See [vault.md](agent-runtime/vault.md#instance-secrets).

After you change `.env`, recreate the container: `docker compose up -d agentos-api`. A plain `restart` keeps the old environment.

## Model selection

A model ID is `provider:model-id` (for example `anthropic:claude-sonnet-4-6`), or `<endpoint>:<served-id>` for a [named endpoint](#openai-compatible-endpoints).

### Resolution order

A code-defined agent (the four built-in agents, team members, team leaders):

1. The override set with `ixora agents set-model` (stored in `ixora.agent_wiring`; survives restarts).
2. The agent's entry in `agent_models.yaml` (`agents.<id>.model`, `team_model`, or `leader_model`).
3. `IXORA_AGENT_MODEL`, `IXORA_TEAM_MODEL`, or `IXORA_LEADER_MODEL`.
4. `defaults.model`, `defaults.team_model`, or `defaults.leader_model` in `agent_models.yaml`.
5. The built-in fallback, `anthropic:claude-sonnet-4-6`.

Team members and team leaders inherit the base model (steps 3 to 5 for `model`) unless their own key is set.

A manifest agent (applied with `ixora agents apply`), resolved each time it loads:

1. The override set with `ixora agents set-model`.
2. The manifest's `model`, only when the instance catalog holds it.
3. The instance default (the base model above).

One run can use another catalog model: `ixora agents run <id> '…' --model <provider:id>`. The agent's default does not change.

The catalog is the configured default models plus `IXORA_MODELS`. If a configured default fails to resolve, the API logs an error and falls back to `anthropic:claude-sonnet-4-6`. A model named per agent or explicitly that fails to resolve raises an error instead.

### Variables

Read by `config/models.py`, merged with `agent_models.yaml` in `agents/config.py`.

| Variable | Default | Description |
|---|---|---|
| `IXORA_AGENT_MODEL` | `defaults.model`, else `anthropic:claude-sonnet-4-6` | Base model for agents. Team members and leaders inherit it |
| `IXORA_TEAM_MODEL` | the base model | Model for team-member variants |
| `IXORA_LEADER_MODEL` | the base model | Model for team leaders |
| `IXORA_MODELS` | unset | Comma-separated catalog entries, for example `openai:gpt-4o,anthropic:claude-opus-4-6`. Listed by ixora's `GET /models` and usable by manifest agents and `--model`. Managed by `ixora stack models add`. A malformed entry is logged and skipped |
| `IXORA_ENDPOINTS` | unset | JSON map of named OpenAI-compatible endpoints. See [OpenAI-compatible endpoints](#openai-compatible-endpoints) |
| `IXORA_EP_<NAME>_API_KEY` | unset | Conventional name for an endpoint's bearer token, referenced by that endpoint's `api_key_var`. Not a typed setting |
| `IXORA_CONTEXT_PROVIDER_MODEL` | the calling agent's model | Model for every context provider's sub-agent (for example `query_web`). Also `defaults.context_provider_model` |
| `IXORA_LEARNING_MODEL` | the base model | Model the learning stores use for extraction. Also `defaults.learning_model` |
| `IXORA_EMBEDDING_MODEL` | `defaults.embedding_model`, else `text-embedding-3-small` | Embedding model for knowledge bases |
| `IXORA_EMBEDDING_PROVIDER` | `defaults.embedding_provider`, else `openai` | Embedding provider. Only `openai` is supported |
| `IXORA_OPENAI_BASE_URL` | unset | Deprecated. Routes every `openai:*` model to this base URL and logs a warning. A named endpoint wins for its prefix. Migrate with `ixora stack models migrate` |
| `IXORA_MODEL_PROVIDER` | unset | Deprecated. Read by the ixora CLI only, for the legacy single-endpoint mode |

### OpenAI-compatible endpoints

Point models at a self-hosted OpenAI-protocol server (vLLM, LiteLLM, Ollama's OpenAI API, and similar) with a named endpoint:

```bash
IXORA_ENDPOINTS='{"vllm":{"base_url":"http://host.docker.internal:8000/v1","api_key_var":"IXORA_EP_VLLM_API_KEY"}}'
IXORA_EP_VLLM_API_KEY=sk-local-token
IXORA_AGENT_MODEL=vllm:llama-3.1-8b
```

- The endpoint name is the model-ID prefix: `vllm:llama-3.1-8b` goes to the `vllm` endpoint. Names match `^[a-z][a-z0-9_-]{0,31}$`.
- `api_key_var` names the variable that holds the bearer token. Omit it for an endpoint without auth. Secrets never go in the JSON.
- A malformed entry is logged and dropped; it never stops the boot.
- Manage endpoints with `ixora stack models endpoint add`, `list`, `show` and `remove`.
- Include the API version path (`/v1`) in `base_url`. From inside the container, reach a server on the host at `host.docker.internal` (Docker Desktop, Podman machine) or the host bridge IP (Linux).
- Embeddings do not use endpoints. `OpenAIEmbedder` always calls `api.openai.com`.

## Model-provider keys

Read by the provider SDKs. `config/api_keys.py` declares them so `example.env` lists them. At least one key for the models you use is required.

| Variable | Default | Description |
|---|---|---|
| `ANTHROPIC_API_KEY` | unset | Anthropic key. The built-in default models are Claude |
| `OPENAI_API_KEY` | unset | OpenAI key. Also used for knowledge-base embeddings, which always call `api.openai.com` |
| `GOOGLE_API_KEY` | unset | For `google:*` models |

Other providers read their own variables (for example `IBM_WATSONX_API_KEY` for watsonx, `OLLAMA_HOST` for Ollama).

## IBM i (Mapepire)

The API opens IBM i jobs itself over Mapepire. No host, user or password is configured here: each tool call runs on a stored connection with that connection's JDBC options (default `access=read call`, the read-only floor). See [agent-runtime/README.md](agent-runtime/README.md).

Read by `config/tools.py`.

| Variable | Default | Description |
|---|---|---|
| `IBMI_MAX_ROWS` | `1000` | Row cap for ad-hoc SQL and YAML tools. Longer results are truncated and flagged in `meta.truncated`. Catalog listings page at 100; DDL generation has its own cap |
| `MAPEPIRE_POOL_MAX_SIZE` | `8` | Jobs per pool (one pool per connection and credential version). Fixed when the pool is created. Checkout is last-in first-out, so sequential calls reuse one job |
| `MAPEPIRE_POOL_MIN_IDLE` | `1` | Idle jobs the sweeper keeps open per pool, so the next call skips the job open (about 1 s). `0` lets a pool drain to zero |
| `MAPEPIRE_POOL_IDLE_TIMEOUT_SECONDS` | `300` | The sweeper closes a job idle longer than this, down to `MAPEPIRE_POOL_MIN_IDLE`. Jobs reopen on demand |
| `MAPEPIRE_MAX_POOLS` | `32` | Pools the process keeps. On overflow the least-recently-used pool with no job in use is closed. A busy pool is never evicted |
| `MCP_TOOL_TIMEOUT_SECONDS` | `30` | Per-request Mapepire deadline for every IBM i tool call; each result page gets its own. Applies per call, so a change needs no new pool. Keeps its historical name (`ibmi_tool_timeout_seconds` in code) |
| `IXORA_USER_TOOLS_DIR` | `/data/user_tools` | Tool files for Studio-built agents. Created at startup when `IXORA_ENABLE_BUILDER` is true |

## Feature flags

Read by `config/features.py` at startup. A change needs a container restart.

| Variable | Default | Description |
|---|---|---|
| `IXORA_SCHEDULER` | `false` | Starts the schedule poller so schedules fire. `app.main` only; `app.multi_main` never starts it. A CLI stack defaults it to `true`. A schedule's run is attributed to its owner and uses bindings only (see [auth/README.md](../auth/README.md#scheduled-runs)) |
| `IXORA_SCHEDULER_BASE_URL` | `http://127.0.0.1:8000` | Loopback URL the poller calls to run a due schedule. Must be the internal uvicorn port, not a published port. Read by `config/runtime.py` |
| `A2A_INTERFACE` | `false` | Serves agno's A2A interface from `app.main`. Under `app.multi_main`, set `a2a_interface` per instance in `instances.yaml` instead |
| `IXORA_ENABLE_BUILDER` | `true` | Creates `IXORA_USER_TOOLS_DIR` at startup. The IBM i Studio Agent (`agents/ibmi_studio_agent.py`) is in no pack, so this flag deploys no agent |
| `IXORA_MEMBER_TOOLKITS` | `true` | `false`: members cannot add personal toolkits (external MCP servers, [toolkits.md](toolkits.md)) and get 403 `member_toolkits_disabled`; only admins add toolkits. Instance toolkits and members' existing personal ones keep working |
| `AGNO_TRACING` | `true` | Available to gate a pack (`gated_by="agno_tracing"`). No built-in pack uses it, and `app.main` always enables tracing |

## Authentication

See [auth/README.md](../auth/README.md). Read by `config/auth.py`.

| Variable | Default | Description |
|---|---|---|
| `IXORA_AUTH` | `token` | `token`: every request needs an access JWT or a service-account token, except the public paths. `none`: local development only; every request runs as the built-in admin `local` |
| `IXORA_ADMIN_TOKEN_SHA256` | unset | SHA-256 (64 hex characters) of the admin's bootstrap sign-in key, registered at boot for principal `admin`. The ixora CLI sets it. Without it, invite the first admin with `python -m auth invite <name> --role admin` in the container |
| `AUTH_RATE_LIMIT` | `100/60` | `<requests>/<seconds>` per client IP on `/auth/login`, `/auth/token` and `/auth/logout`. Kept in memory and reset on restart: abuse prevention, not a security guarantee |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | Read by uvicorn: proxy addresses it trusts for client IPs. Set it behind a proxy or route so the rate limit sees real clients |

In token mode the boot refuses `JWT_VERIFICATION_KEY` and `JWT_JWKS_FILE`: agno would trust any key they name. `OS_SECURITY_KEY` is ignored. The vault refuses all three as instance-secret names. The JWT signing keys are derived from the vault key file.

## Vault

Stored connection passwords and instance secrets are AES-256-GCM encrypted in Postgres. See [vault.md](agent-runtime/vault.md). Read by `config/vault.py`.

| Variable | Default | Description |
|---|---|---|
| `IXORA_VAULT_KEY_FILE` | `/data/ixora-vault.key` | File holding the vault keys (base64url, one per line; the first encrypts). Generated on first boot only while the vault is empty. Once secrets exist, the boot refuses a missing file or a file without their key. Back it up apart from the database |

## Database

Read by `config/database.py`. The defaults match the compose `agentos-db` service.

| Variable | Default | Description |
|---|---|---|
| `DATABASE_URL` | unset | Full connection string. Overrides the `DB_*` variables. `postgres://` and `postgresql://` are rewritten to `postgresql+psycopg://` |
| `DB_DRIVER` | `postgresql+psycopg` | SQLAlchemy driver |
| `DB_USER` | `ai` | Postgres user |
| `DB_PASS` | `ai` | Postgres password |
| `DB_HOST` | `localhost` | Postgres host. Compose and the CLI set `agentos-db` |
| `DB_PORT` | `5432` | Postgres port |
| `DB_DATABASE` | `ai` | Database name. A CLI stack uses `ai_<instance-id>` per instance unless `IXORA_DB_ISOLATION=shared` |
| `WAIT_FOR_DB` | unset | Read by `scripts/entrypoint.sh`. When `true`, the container waits until Postgres at `DB_HOST:DB_PORT` answers before it starts the API, and exits after 300 s. Compose and CLI stacks set it |
| `IXORA_DB_IMAGE` | `agnohq/pgvector:18` | Read by compose: the Postgres image. On ppc64le, set `ghcr.io/ibmi-agi/ixora-db:<release>`, for example `v1.0.0`; the `latest` tag no longer moves |

## Multi-system identity

Read by `config/system.py`. A CLI stack sets both per instance.

| Variable | Default | Description |
|---|---|---|
| `IXORA_SYSTEM_ID` | unset | Instance ID. When set, built-in agent IDs get the suffix `--<id>` (for example `ibmi-agent--prod`), and the JWT audience becomes `ixora:<id>` (otherwise `ixora:default`) |
| `IXORA_SYSTEM_NAME` | unset | Display name. When set, built-in agent names get the suffix ` (<name>)` |

## Runtime and server

Read by `config/runtime.py` unless a row says otherwise.

| Variable | Default | Description |
|---|---|---|
| `LOG_LEVEL` | `INFO` | Level for agno, uvicorn, httpx and ixora's own loggers (`connections`, `agents.tools.ibmi`, `mapepire`) |
| `CORS_ORIGINS` | `*` | Comma-separated allowed origins. `*` echoes any origin with credentials enabled, which is safe because every credential travels in the `Authorization` header. An explicit list allows exactly those origins; `app.main` adds agno's default origins, `app.multi_main` does not |
| `RUNTIME_ENV` | `prd` | `dev` turns on reload for `python -m app.multi_main`. Compose starts uvicorn directly, so there it has no effect; use `UVICORN_RELOAD` |
| `PORT` | `8000` | Port for `python -m app.multi_main` |
| `IXORA_VERSION` | `dev` | The image's release, baked in by the `IXORA_VERSION` build-arg. `GET /info` reports it as `os_version` |
| `IXORA_MCP_ALLOWED_HOSTS` | `agentos-api` | Comma-separated hosts `/mcp` answers to; `localhost`, `127.0.0.1` and `[::1]` are always allowed, and `*.example.com` matches subdomains. Any other `Host` gets `400 invalid_host` (agno's DNS-rebinding guard). Add the name remote MCP clients or a reverse proxy use |
| `DATA_DIR` | `/data` | Declared; no code reads it today. Compose sets it to `/data` |
| `IAASSIST_DEPLOYMENT_CONFIG` | `app/config/deployments/full.yaml` | Pack selection for `app.main`. See [deployment.md](deployment.md) |
| `IAASSIST_INSTANCES_CONFIG` | `app/config/instances.yaml` | Instance list for `app.multi_main`. See [instances.md](instances.md) |
| `UVICORN_RELOAD` | `false` | Read by uvicorn, passed through by `compose.yaml`. `1`, `true` or `yes` runs uvicorn with `--reload`; any other value except `0`, `false` or `no` stops the boot. Off by default because the reload supervisor does not notice a dead worker (#262); see [docker-guide.md](docker-guide.md#hot-reload-opt-in) |
| `WATCHFILES_FORCE_POLLING` | `true` while `UVICORN_RELOAD` is set | Read by the reload watcher. Polling is needed on a Podman machine, whose bind mount sends no file events (#271). Set `false` on Docker Desktop to keep event-based watching |
| `WATCHFILES_POLL_DELAY_MS` | `300` | Read by the reload watcher. Raise it to cut the CPU cost of polling |
| `PRINT_ENV_ON_LOAD` | `false` | Read by `scripts/entrypoint.sh`. `true` prints the container environment at boot. Values of names containing `KEY`, `TOKEN`, `PASS`, `SECRET` or `URL` print as `********`. Off by default because container logs reach more people than `.env` |

Compose also sets `AGNO_DEBUG=True` for the repo stack.

## Integrations

Read by `config/tools.py`.

| Variable | Default | Description |
|---|---|---|
| `PARALLEL_API_KEY` | unset | Bearer token for the Parallel.ai search used by every agent's `query_web` sub-agent. Without it, the keyless rate-limited endpoint is used |
| `SLACK_TOKEN` | unset | Slack bot token (`xoxb-…`). Enables the `ibmi-team` leader's Slack tools and the built-in `slack` toolkit that manifest agents list. An instance credential: every agent that uses `slack` posts as this bot. Store it with `ixora secrets set SLACK_TOKEN` (applies at restart). See [toolkits.md](toolkits.md#built-in-slack) |
| `RAG_API_URL` | `http://rag-api:8000` | Base URL of the RAG retrieval API (compose `rag` profile). From the host, use `http://localhost:8003`. No built-in agent calls it today |
| `RAG_API_TIMEOUT` | `30` | RAG request timeout in seconds. Compose sets `120` |

## ixora CLI stacks

A stack installed with `ixora stack install` keeps its settings in `~/.ixora/.env`. Change them with `ixora stack config set <KEY> <VALUE>` (or `ixora stack config edit`), then `ixora stack restart`. The CLI's configuration docs (`ixora-cli/docs/configuration.md`) list every file and key.

What the API container receives:

- Every key in `~/.ixora/.env`, through the generated `~/.ixora/api.env`, except the `SYSTEM_<ID>_AGENTOS_KEY` credentials and keys only the CLI uses (`IXORA_VERSION`, `IXORA_PREVIOUS_VERSION`, `IXORA_PROFILE`, `IXORA_API_PORT`, `IXORA_DB_ISOLATION`, `IXORA_DB_IMAGE`, `GHCR_TOKEN`, `GHCR_TOKEN_EXPIRES`, `IXORA_DEFAULT_INSTANCE`, `IXORA_DEFAULT_SYSTEM`, `IXORA_RUNTIME`). A value stored as a secret reference never enters `api.env`; the CLI resolves it and passes it through compose interpolation. A new variable needs no template change.
- Values the generated compose file sets, which win over `api.env`: `DB_*`, `IXORA_SYSTEM_ID`, `IXORA_SYSTEM_NAME`, `IAASSIST_DEPLOYMENT_CONFIG`, `DATA_DIR`, `RUNTIME_ENV=docker`, `WAIT_FOR_DB`, `OLLAMA_HOST`, `IXORA_AUTH=token`, `IXORA_ADMIN_TOKEN_SHA256` and `IXORA_VAULT_KEY_FILE=/run/secrets/ixora-vault.key`. A CLI stack always runs token auth.
- `IXORA_SCHEDULER=true` unless `~/.ixora/.env` sets it, so schedules fire on a CLI stack. `ixora stack config set IXORA_SCHEDULER false` turns them off.

Credentials on the host:

- The CLI generates each stack instance's bootstrap sign-in key and keeps it as `SYSTEM_<ID>_AGENTOS_KEY` in `~/.ixora/.env`. The container gets only its SHA-256. `ixora login` replaces the key.
- Exchanged access tokens are cached in `~/.ixora/cache/jwt/` (mode 0600).
- The vault key file is `~/.ixora/secrets/<id>.vault.key` (`shared.vault.key` under `IXORA_DB_ISOLATION=shared`), mounted read-only.
- IBM i passwords are never written on the host. `ixora connections add` stores them in the instance's vault.

## Troubleshooting

- **A variable has no effect (repo stack).** `docker compose restart` reuses the old environment. Run `docker compose up -d agentos-api`.
- **A variable has no effect (CLI stack).** Run `ixora stack restart` so `api.env` is regenerated. Variables the compose file sets (listed above) cannot be changed with `stack config set`.
- **Which IBM i user runs a tool call?** The user profile of the connection bound to the agent's profile slot, or of the caller's default connection. The tool envelope's `ran_as` shows it. See [agent-runtime/README.md](agent-runtime/README.md#one-tool-call).
