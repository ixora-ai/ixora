# Configuration reference

Every environment variable the API reads, and how a model is chosen.

- Typed settings live in `config/*.py` and are read once at startup (`config.settings`). `example.env` is generated from them: after you change a field, run `make sync-env`.
- A few variables are read by compose, the container entrypoint or uvicorn instead. Their rows say so.
- IBM i host, user and password are never environment variables. Store them with `ixora connections add`.

## Where settings come from

| Deployment | File | How it reaches the API |
|---|---|---|
| Repo compose stack | `.env` in the repo root (copy `example.env`) | `env_file: .env`. `compose.yaml` also sets some variables itself |
| Release compose file | `.env` next to the release's `compose.yaml` (copy `example.env`) | `env_file: .env`. See [Release compose](#release-compose) |
| Railway | `.env.railway` (template `example.env.railway`) | `scripts/railway_up.sh`. Internal testing only; see [railway.md](railway.md) |

Instance secrets stored in the vault (`ixora secrets set SLACK_TOKEN`) are exported at boot when the variable is unset or empty. An explicit environment value wins. See [vault.md](agent-runtime/vault.md#instance-secrets).

After you change `.env`, recreate the container: `docker compose up -d agentos-api`. A plain `restart` keeps the old environment.

## Model selection

A model ID is `provider:model-id` (for example `anthropic:claude-sonnet-4-6`), or `<endpoint>:<served-id>` for a [named endpoint](#openai-compatible-endpoints).

### Resolution order

A code-defined agent (the four built-in agents, team members, team leaders):

1. The override set with `ixora agents set-model` (stored in `ixora.agent_wiring`; survives restarts).
2. The agent's entry in `agent_models.yaml` (`agents.<id>.model`, `team_model`, or `leader_model`).
3. For a team member or team leader: `IXORA_TEAM_MODEL` or `IXORA_LEADER_MODEL`, then `defaults.team_model` or `defaults.leader_model` in `agent_models.yaml`.
4. The [default model](#default-model).

A manifest agent (applied with `ixora agents apply`), resolved each time it loads:

1. The override set with `ixora agents set-model`.
2. The manifest's `model`, only when the instance catalog holds it.
3. The [default model](#default-model).

One run can use another catalog model: `ixora agents run <id> '…' --model <provider:id>`. The agent's default does not change.

`PATCH /teams/{id}/model` switches a code-defined team's leader (or, with `member_id`, one member) to another model until the API restarts. The model must be in the catalog; any other model is refused with `400 model_not_in_catalog`.

The catalog is what agents may run:

- the environment entries: the configured default models, then `IXORA_MODELS` (`source: "environment"`; the API cannot change them);
- the models an admin adds with `ixora models add` (`POST /models`, `source: "api"`). An add or remove applies on the next request, with no restart.

`GET /models` returns the catalog. A model is added only when it builds, and a prefix that is not `anthropic`, `openai`, `google`, a [custom provider](#custom-providers), an environment provider or an agno provider must name a stored [model provider](#model-providers). Catalog rows and stored providers live in the database, so one add applies to every API on that database.

If a configured default fails to resolve, the API logs an error and falls back to `anthropic:claude-sonnet-4-6`. A model named per agent or explicitly that fails to resolve raises an error instead.

### Default model

The default model is the model agents run on when nothing above sets one. It is the first of:

1. The model an admin stores with `ixora models default <provider:id>` (`PUT /models/default`, `source: "api"`). It must be in the catalog and build.
2. `IXORA_AGENT_MODEL`.
3. `defaults.model` in `agent_models.yaml`.
4. The built-in fallback, `anthropic:claude-sonnet-4-6`.

Steps 2 to 4 are the environment default (`source: "environment"`).

- **No restart.** The API process that takes the write applies it at once. Every other process on the database reads the stored value every 5 seconds and applies a change. Agents on the default use it on their next request; a run in flight finishes on the model it started with.
- **What follows it.** Code-defined agents, team members and team leaders with no override and no pin; manifest agents on the default; the learning stores unless `IXORA_LEARNING_MODEL` is set; the `query_web` sub-agent unless `IXORA_CONTEXT_PROVIDER_MODEL` is set; the built-in Ixora Assistant (the team `superagent`), Platform Builder and Mini Agent ([Company OS](deployment.md#company-os-and-ixora-assistant)). `ixora agents set-model` does not apply to the built-in agents. An agent Platform Builder creates is a stored agent and keeps the model stored at creation; that model must stay in the catalog ([agent-builder.md](agent-builder.md#ownership-versions-and-wiring)).
- **No default configured.** The environment default always resolves to a model, and building a model contacts no provider, so an instance boots with no provider key. The first run on that model, Ixora Assistant's included, then fails at the provider.
- **Show and clear.** `ixora models default` shows it (`GET /models/default` returns `model` and `source`), and each `GET /models` entry carries `default` (exactly one is `true`). `ixora models default --clear` (`DELETE /models/default`) returns to the environment default.
- **Removing it from the catalog** is refused with `409 model_in_use`. Change or clear the default first.
- **A stored model that can no longer run** (it left the catalog, or no longer builds) is logged once, and the environment default applies.
- It is stored in `ixora.runtime_settings` (key `default_model`), so one default applies to every API on that database.

### Variables

Read by `config/models.py`, merged with `agent_models.yaml` in `agents/config.py`.

| Variable | Default | Description |
|---|---|---|
| `IXORA_AGENT_MODEL` | `defaults.model`, else `anthropic:claude-sonnet-4-6` | The environment default model. A [default model](#default-model) stored with `ixora models default` wins over it |
| `IXORA_TEAM_MODEL` | the default model | Pins the team-member model. Unset, team members follow the default model |
| `IXORA_LEADER_MODEL` | the default model | Pins the team-leader model. Unset, team leaders follow the default model |
| `IXORA_MODELS` | unset | Comma-separated catalog entries, for example `openai:gpt-4o,anthropic:claude-opus-4-6`. Listed by ixora's `GET /models` and usable by manifest agents and `--model`. Read at startup; the API cannot change them. `ixora models add` adds a model to a running instance instead. A malformed entry is logged and skipped |
| `IXORA_ENDPOINTS` | unset | JSON map of named OpenAI-compatible endpoints. See [OpenAI-compatible endpoints](#openai-compatible-endpoints) |
| `IXORA_EP_<NAME>_API_KEY` | unset | Conventional name for an endpoint's bearer token, referenced by that endpoint's `api_key_var`. Not a typed setting |
| `IXORA_CONTEXT_PROVIDER_MODEL` | the default model | Model for every context provider's sub-agent (for example `query_web`). Also `defaults.context_provider_model` |
| `IXORA_LEARNING_MODEL` | the default model | Model the learning stores use for extraction. Also `defaults.learning_model` |
| `IXORA_EMBEDDING_MODEL` | `defaults.embedding_model`, else `openai:text-embedding-3-small` | Embedding model of the built-in knowledge bases, and the default for created ones, as `provider:model`. See [Embedding model](#embedding-model) |

### OpenAI-compatible endpoints

To add a self-hosted OpenAI-protocol server with no restart, add it as a [model provider](#model-providers): `ixora models providers add vllm-lab --base-url http://gpu.acmedev:8000/v1`.

A named endpoint in the environment does the same, applied at startup:

```bash
IXORA_ENDPOINTS='{"vllm":{"base_url":"http://host.docker.internal:8000/v1","api_key_var":"IXORA_EP_VLLM_API_KEY"}}'
IXORA_EP_VLLM_API_KEY=sk-local-token
IXORA_AGENT_MODEL=vllm:llama-3.1-8b
```

- The endpoint name is the model-ID prefix: `vllm:llama-3.1-8b` goes to the `vllm` endpoint. Names match `^[a-z][a-z0-9_-]{0,31}$`.
- `api_key_var` names the variable that holds the bearer token. Omit it for an endpoint without auth. Secrets never go in the JSON.
- A malformed entry is logged and dropped; it never stops the boot.
- Endpoints are read at startup. Change them in the environment and restart the instance.
- Include the API version path (`/v1`) in `base_url`. From inside the container, reach a server on the host at `host.docker.internal` (Docker Desktop, Podman machine) or the host bridge IP (Linux).
- An endpoint is an environment provider: `ixora models providers list` shows it, and the API cannot change it.
- An endpoint also serves embeddings: `IXORA_EMBEDDING_MODEL=vllm:bge-m3` embeds through the `vllm` endpoint.

### Embedding model

`IXORA_EMBEDDING_MODEL` sets the embedder of every built-in knowledge base (User Documents, IBM i Security Knowledge, IBM i Learned Knowledge), and the default embedder of a knowledge base created with `ixora knowledge create`. A created knowledge base keeps its own embedder: changing this setting leaves it alone. See [knowledge.md](knowledge.md#created-knowledge-bases). It takes `provider:model`, like a chat model. The provider is the text before the first colon, so `ollama:nomic-embed-text:latest` keeps its tag.

| Provider | Example | Credentials |
|---|---|---|
| `openai` | `openai:text-embedding-3-small` | the `openai` [model provider](#model-providers), stored or `OPENAI_API_KEY` |
| `google` | `google:gemini-embedding-001` | the `google` model provider, stored or `GOOGLE_API_KEY` |
| `openrouter` | `openrouter:openai/text-embedding-3-small` | the `openrouter` model provider, stored or `OPENROUTER_API_KEY` |
| a stored OpenAI-compatible provider | `gpu-box:bge-m3` | that provider's URL and key |
| an `IXORA_ENDPOINTS` name | `vllm:bge-m3` | the endpoint's URL and `api_key_var` |
| `ollama` | `ollama:nomic-embed-text` | `OLLAMA_HOST` (default `http://localhost:11434`) |
| `vllm` | `vllm:BAAI/bge-m3` | `VLLM_BASE_URL` (default `http://localhost:8000/v1/`) and `VLLM_API_KEY` |
| `cohere` | `cohere:embed-english-v3.0` | `CO_API_KEY` |
| `azure-openai` | `azure-openai:text-embedding-3-small` | `AZURE_EMBEDDER_OPENAI_API_KEY`, `AZURE_EMBEDDER_OPENAI_ENDPOINT`, `AZURE_EMBEDDER_DEPLOYMENT`, `AZURE_EMBEDDER_OPENAI_API_VERSION` |
| `aws-bedrock` | `aws-bedrock:cohere.embed-multilingual-v3` | the AWS credential chain (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_REGION`, ...) |

- The model provider store holds only the first four rows' providers. `ollama`, `vllm`, `cohere`, `azure-openai` and `aws-bedrock` are agno provider names, which the store refuses, so their SDKs read the variables above. To reach an Ollama or vLLM server through the store instead, add an OpenAI-compatible provider under another name at its `/v1` URL.
- watsonx and other OpenAI-compatible services go through a stored OpenAI-compatible provider or an endpoint.
- Every embedding package ships in the image. A missing one stops the boot with an error naming the provider and the package.
- Dimensions come from agno's class (`openai`, `google`, `aws-bedrock`, `azure-openai`), from a short list of common models (`nomic-embed-text`, `mxbai-embed-large`, `all-minilm`, Cohere's `embed-*` models), or else from one test embedding at boot. When that test fails, the boot logs a warning and knowledge ingest fails until the model answers and the instance restarts.
- `ixora status` and `GET /models/embedder` show the embedder and its dimensions.
- The boot warns when a stored provider the embedder needs is missing.

To switch embedders, change the setting, restart, and re-ingest. Each vector table records the embedder that built it (`ixora.knowledge_embedders`). At boot, a knowledge base whose vectors another embedder built is logged as `knowledge base X was built with Y ... re-ingest it`, and its search finds nothing useful until you delete its content, restart, and upload the content again. Delete the content before you switch to skip the second restart. See [knowledge.md](knowledge.md#embedding-model).

## Model providers

A model provider is a named sign-on to a model API. Its name is the model-ID prefix, and its kind comes from the name:

| Name | Kind | URL | Key |
|---|---|---|---|
| `anthropic` | anthropic | `https://api.anthropic.com` | required |
| `openai` | openai | `https://api.openai.com/v1` | required |
| `google` | google | `https://generativelanguage.googleapis.com` | required |
| a [custom provider](#custom-providers): `deepseek`, `xai`, `together`, ... | custom | agno's URL for the provider | required |
| any other allowed name | openai-compatible | its `base_url` (include `/v1`) | optional |

A provider comes from one of two places. Use stored providers: the key is sealed in the vault, masked in logs and stored runs, and changed with no restart. An environment provider's key sits in plain text in `.env`, the container environment and anything that prints it.

**Stored providers.** An admin adds one with `ixora models providers add <name>` (`POST /model-providers`). The API sends one request with the key to list the provider's models, and stores the provider only when the key is accepted. The key is sealed in the vault. `update` changes the key or URL, and agents use the change on their next model call, with no restart. See [agent-runtime/README.md](agent-runtime/README.md#model-providers-and-the-catalog).

**Environment providers.** A built-in provider is an environment provider when any of its variables is set to a non-empty value, and a custom provider when its key variable is (`DEEPSEEK_API_KEY` for `deepseek`). Each `IXORA_ENDPOINTS` entry is one too.

| Provider | Variables |
|---|---|
| `anthropic` | `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_BASE_URL` |
| `openai` | `OPENAI_API_KEY`, `OPENAI_BASE_URL` |
| `google` | `GOOGLE_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_GENAI_USE_VERTEXAI`, `GOOGLE_GEMINI_BASE_URL` |

Rules:

- **The environment wins.** An environment provider's models read its variables, as the provider SDKs do. A stored provider of the same name is unused and listed with `active: false`.
- **The API cannot change an environment provider.** Adding, updating or checking one is refused with `provider_from_environment`. Change the variables and restart the instance.
- **Provider settings cannot be instance secrets.** `ixora secrets set` refuses the variables above, each custom provider's key variable, `OPENAI_ORG_ID` and `OPENAI_PROJECT_ID`, and the proxy and CA variables (`HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY`, `NO_PROXY`, `SSL_CERT_FILE`, `SSL_CERT_DIR`, `REQUESTS_CA_BUNDLE`). It also refuses `OLLAMA_API_KEY` (with a key, agno's `ollama:` models call ollama.com instead of `OLLAMA_HOST`) and every name that does not end in `_KEY`, `_TOKEN`, `_SECRET` or `_PASSWORD`, such as `OLLAMA_HOST`.
- **Reserved names.** `custom`, `openai-compatible`, and every other name agno resolves to its own model class (`ollama`, `vllm`, `lmstudio`, `litellm`, `azure`, `ibm`, and others) cannot be provider names. Models on those prefixes use agno's class and its variables (for example `OLLAMA_HOST`). To reach such a server through the API, add an OpenAI-compatible provider under another name at its `/v1` URL.
- **Embeddings need `openai`.** Knowledge search and learned knowledge embed with the `openai` provider, stored or from the environment. The boot logs a warning when there is none.
- **URLs.** An OpenAI-compatible provider's URL is http or https, with no user info, query or fragment, and its host must not resolve to a link-local address (169.254.0.0/16, fe80::/10, or `fd00:ec2::254`). Loopback and private addresses are allowed.

### Custom providers

A custom provider is one of agno's own model providers that authenticates with one API key, such as `deepseek`, `xai` or `together`. Its name is agno's prefix, so its models are `<name>:<model-id>` (for example `deepseek:deepseek-chat`), and agno's class builds them from agno's URL for the provider.

```bash
ixora models providers add deepseek      # prompts: API key for deepseek (DEEPSEEK_API_KEY)
ixora models add deepseek:deepseek-chat
```

- **Which providers.** `GET /model-providers/supported` (`ixora models providers add`, then "Custom API provider") lists them with their key variable and URL. They are read from agno once per process: its providers other than the built-ins whose class imports in the image, is built on the OpenAI client, and has a fixed URL. That leaves out providers that need more than a key (AWS, Azure, Vertex AI, Cloudflare, LangDB), local servers (Ollama, vLLM, LM Studio) and SDK gateways (LiteLLM, Portkey): add those as an OpenAI-compatible provider. Providers on their own SDKs (Groq, Mistral, Cohere, Cerebras) are not in the image.
- **Key variable.** The variable agno's class reads the key from: `<NAME>_API_KEY` (`DEEPSEEK_API_KEY`, `XAI_API_KEY`), or agno's own name where it differs (`V0_API_KEY` for `vercel`, `MIMO_API_KEY` for `xiaomi`, `COMETAPI_KEY` for `cometapi`, `RAMP_ROUTER_API_KEY` for `ramp`).
- **Stored.** Adding one needs the key and takes no URL. The API lists the provider's models at its URL with the key (`Authorization: Bearer`); 401 or 403 is `provider_auth_failed`, and a URL that does not list models stores the provider with a warning that the key was not checked. The key is sealed to the provider and its URL, and a new key applies on the next model call.
- **From the environment.** With the key variable set in the instance environment, the provider is an environment provider: agno's class reads the variable, and the API cannot add or change it.
- **agno upgrades.** A stored key is bound to the URL it was added for. If a new agno version moves a provider's URL, its models fail with "its stored key cannot be read" until an admin gives the key again: `ixora models providers update <name> --new-api-key`.

## IBM i (Mapepire)

The API opens IBM i jobs itself over Mapepire. No host, user or password is configured here: each tool call runs on a stored connection with that connection's JDBC options (default `access=read call`, the read-only floor). See [agent-runtime/README.md](agent-runtime/README.md).

Mapepire connects directly and ignores `HTTP_PROXY`, `HTTPS_PROXY` and `NO_PROXY`: the API must reach each IBM i's Mapepire port (default 8076) without a proxy. The certificate probe and the sign-on take the same path.

Read by `config/tools.py`.

| Variable | Default | Description |
|---|---|---|
| `IBMI_MAX_ROWS` | `1000` | Row cap for ad-hoc SQL and YAML tools. Longer results are truncated and flagged in `meta.truncated`; a result too large to hold in memory is refused (`RUNTIME_RESULT_TOO_LARGE`). Catalog listings page at 100; DDL generation has its own cap |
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
| `IXORA_SCHEDULER` | `true` | Starts the schedule poller so schedules and Company Routines fire, and Company's automation tick runs. A schedule's run is attributed to its owner and uses bindings only (see [auth/README.md](../auth/README.md#scheduled-runs)) |
| `IXORA_DURABLE_QUEUE` | `true` | agno's durable run queue on the main database. A background run (`background=true`) is stored as a row of `ai.agno_jobs` and runs in the API process's queue worker. With `stream=false` the request answers 202; agno's default, `stream=true`, answers with an event stream that stays open until the run ends. Company Tasks run only through it. See [Background runs](#background-runs) |
| `IXORA_COMPANY` | `true` | Company OS (`/company/*`, Mini Agent) and Ixora Assistant with Platform Builder. With the scheduler or the queue off, the boot logs a warning: Routines never fire, or Tasks answer 503. See [deployment.md](deployment.md#company-os-and-ixora-assistant) |
| `IXORA_SCHEDULER_BASE_URL` | `http://127.0.0.1:8000`, or `http://127.0.0.1:<IXORA_LOOPBACK_PORT>` when that is set | URL the poller calls, with agno's internal service token, to run a due schedule. Must be a loopback URL (`127.0.0.1`, `localhost` or `[::1]`; the boot refuses any other) at the internal uvicorn port, not a published port. Read by `config/runtime.py` |
| `IXORA_LOOPBACK_PORT` | unset | When set, the API also serves plain HTTP on `127.0.0.1:<port>` (a second listener of the same app, `app/loopback.py`), and the scheduler calls it. Set it when the main listener serves TLS (uvicorn `--ssl-certfile`), which the scheduler's loopback call cannot use. Read by `config/runtime.py` |
| `A2A_INTERFACE` | `false` | Serves agno's A2A interface from `app.main` |
| `IXORA_ENABLE_BUILDER` | `true` | Creates `IXORA_USER_TOOLS_DIR` at startup. The IBM i Studio Agent (`agents/ibmi_studio_agent.py`) is in no pack, so this flag deploys no agent |
| `IXORA_MEMBER_TOOLKITS` | `true` | `false`: members cannot add personal toolkits (external MCP servers, [toolkits.md](toolkits.md)) and get 403 `member_toolkits_disabled`; only admins add toolkits. Instance toolkits and members' existing personal ones keep working |
| `AGNO_TRACING` | `true` | `false` turns off agno's tracing in `app.main` (spans in `agno_spans`, masked as in [architecture.md](architecture.md#redaction)). Also available to gate a pack (`gated_by="agno_tracing"`) |

### Background runs

With `IXORA_DURABLE_QUEUE` on, a run started with `background=true` is a row of `ai.agno_jobs` before the API answers. With `stream=false` the answer is `202` with `run_id`, `session_id` and `status: PENDING` (the CLI sends `stream=false`). With agno's default `stream=true` it is a `200` event stream of the queued run, open until the run ends. The API process's queue worker claims it and runs it. agno's queue defaults apply:

- Up to 32 runs at once per process (`AGNO_BACKGROUND_MAX_CONCURRENCY`), and one at a time per session.
- A run times out after 1 hour.
- One attempt: a run interrupted by a restart ends in `ERROR` and is not run again. An admin can requeue it (`POST /queue/jobs/{id}/requeue`).
- A queued run that has not started survives a restart that keeps `IXORA_SYSTEM_ID`.

The worker runs outside the request that submitted the run:

- IBM i tool calls resolve their connection for the person or service account that submitted the run, as an inline run does (`runtime/resolve.py`). This includes the runs a queued run starts: a team's members, workflow steps, and agents Ixora Assistant runs. A schedule's run, a Company Task or Routine run, and a run Ixora Assistant started in the background (`start_background_run`) use bindings only. Exception: under `IXORA_AUTH=none`, agno records nothing that marks a schedule's run, so in the worker it runs as `local` and can use `local`'s default connection.
- If the submitter is disabled, or their service account is revoked or expires, before the run reaches a tool call, the call is refused (`submitter_inactive`): it reveals no connection password and no toolkit header, as a request with that credential would be refused.
- A per-run `model` is refused with `400 model_not_supported_in_background`. Run in the foreground to pick a model for one run. A background run that uploads files is not refused: agno runs it in the API process, not the queue, and the model applies. A schedule whose payload names a `model` for an agent run is refused with the same error when it is created or its payload changes, because the scheduler always submits background runs.
- Each job carries the instance id (`IXORA_SYSTEM_ID`), and a worker claims only jobs with its own id or none. When several APIs share one database, each API's worker claims only its own jobs. If `IXORA_SYSTEM_ID` changes, or is unset, on a database that holds queued or paused jobs, those jobs keep the old id: no worker claims them, and later runs in their sessions wait behind them. A continue or a requeue keeps the old id too. The boot logs a warning for each such id. Restore the old `IXORA_SYSTEM_ID`, or cancel the runs.
- The job's payload keeps the submitter's authority for the retention period (one day after the run ends): the access token's claims (`sub`, `sid`, `role`, expiry), not the token itself.

`/queue/jobs`, `/queue/jobs/{id}`, `/queue/jobs/{id}/requeue` and `/queue/stats` are admin-only.

## Authentication

Model and procedures: [docs/auth/](auth/README.md). Module reference: [auth/README.md](../auth/README.md). Read by `config/auth.py`.

| Variable | Default | Description |
|---|---|---|
| `IXORA_AUTH` | `token` | `token`: every request needs an access JWT or a service-account token, except the public paths. `none`: local development only, and the boot refuses it without `RUNTIME_ENV=dev`; every request from this machine (a `localhost` `Host` and, if any, a `localhost` `Origin`) runs as the built-in admin `local`, and any other is `403 loopback_only`. See [auth/README.md](../auth/README.md#modes) |
| `IXORA_ADMIN_TOKEN_SHA256` | unset | SHA-256 (64 hex characters) of the admin's bootstrap sign-in key, registered at boot for principal `admin`. Set it yourself to the SHA-256 of a sign-in key you generate (an example is [railway.md → Deploy](railway.md#deploy), step 5). Without it, invite the first admin with `python -m auth invite <name> --role admin` in the container |
| `AUTH_RATE_LIMIT` | `100/60` | `<requests>/<seconds>` per client IP on `/auth/login`, `/auth/token` and `/auth/logout`. Kept in memory and reset on restart: abuse prevention, not a security guarantee. Separately, 10 failed passwords for a name from one client IP lock that name out from that IP for 15 minutes, and at most 4 password checks run at once. Fewer client IPs than that cannot keep the checks from others only while this limit allows at most 170 requests per window (the default does): above that, 3 addresses can fill the queue of 512 waiting sign-ins |
| `IXORA_AUDIT_RETENTION_DAYS` | `30` | Days (1 to 3650) the decision trail (`ai.agno_authz_decisions`) keeps a row. The API prunes older rows at startup and then daily. The change trail of role and assignment changes is never pruned. See [auth/README.md](../auth/README.md#audit-trail) |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | Read by uvicorn: proxy addresses it trusts for client IPs. Set it behind a proxy or route so the rate limit sees real clients |

In token mode the boot refuses `JWT_VERIFICATION_KEY` and `JWT_JWKS_FILE`: agno would trust any key they name. `OS_SECURITY_KEY` is ignored. The vault refuses all three as instance-secret names. The JWT signing keys are derived from the vault key file.

## Vault

Stored connection passwords, toolkit header values, model provider keys and instance secrets are AES-256-GCM encrypted in Postgres. Key placement, rotation and backup: [docs/auth/vault.md](auth/vault.md). Encryption format and threat model: [agent-runtime/vault.md](agent-runtime/vault.md). Read by `config/vault.py`.

| Variable | Default | Description |
|---|---|---|
| `IXORA_VAULT_KEY_FILE` | `/data/ixora-vault.key` | File holding the vault keys (base64url, one per line; the first encrypts). Generated on first boot only while the vault is empty. Once secrets exist, the boot refuses a missing file or a file without their key. Back it up apart from the database |

## Database

Read by `config/database.py`. The user and database defaults match the compose `agentos-db` service; the password has no default, and compose refuses to start without `DB_PASS`.

| Variable | Default | Description |
|---|---|---|
| `DATABASE_URL` | unset | Full connection string. Overrides the `DB_*` variables. `postgres://` and `postgresql://` are rewritten to `postgresql+psycopg://` |
| `DB_DRIVER` | `postgresql+psycopg` | SQLAlchemy driver |
| `DB_USER` | `ai` | Postgres user |
| `DB_PASS` | unset | Postgres password. Outside `RUNTIME_ENV=dev` the boot refuses `ai`, the old dev default, also inside `DATABASE_URL` |
| `DB_HOST` | `localhost` | Postgres host. The repo compose file sets `agentos-db`; the release compose file sets `db` |
| `DB_PORT` | `5432` | Postgres port |
| `DB_DATABASE` | `ai` | Database name |
| `WAIT_FOR_DB` | unset | Read by `scripts/entrypoint.sh`. When `true`, the container waits until Postgres at `DB_HOST:DB_PORT` answers before it starts the API, and exits after 300 s. Both compose files set it |
| `IXORA_DB_IMAGE` | `agnohq/pgvector:18` | Read by compose: the Postgres image. On ppc64le, set `ghcr.io/ixora-ai/ixora-db:<release>`, for example `v1.0.0`; the `latest` tag no longer moves |

## Multi-system identity

Read by `config/system.py`.

| Variable | Default | Description |
|---|---|---|
| `IXORA_SYSTEM_ID` | unset | Instance ID. When set, built-in agent IDs get the suffix `--<id>` (for example `ibmi-agent--prod`), the JWT audience becomes `ixora:<id>` (otherwise `ixora:default`), and background runs are stamped with it ([background runs](#background-runs)) |
| `IXORA_SYSTEM_NAME` | unset | Display name. When set, built-in agent names get the suffix ` (<name>)` |

## Runtime and server

Read by `config/runtime.py` unless a row says otherwise.

| Variable | Default | Description |
|---|---|---|
| `LOG_LEVEL` | `INFO` | Level for agno, uvicorn, httpx and ixora's own loggers (`connections`, `agents.tools.ibmi`, `mapepire`, `auth`) |
| `CORS_ORIGINS` | `*` | Comma-separated allowed origins. `*` echoes any origin with credentials enabled, which is safe because every credential travels in the `Authorization` header. An explicit list allows exactly those origins, and `app.main` adds agno's default origins. Ignored under `IXORA_AUTH=none`, which allows only `http(s)://localhost`, `127.0.0.1` and `[::1]` origins |
| `RUNTIME_ENV` | `prd` | `dev` (compose sets it): allows `IXORA_AUTH=none` and the database password `ai`. Reload is `UVICORN_RELOAD` |
| `IXORA_VERSION` | `dev` | The image's release, baked in by the `IXORA_VERSION` build-arg. `GET /info` reports it as `os_version` |
| `DATA_DIR` | `/data` | Declared; no code reads it today. Compose sets it to `/data` |
| `IAASSIST_DEPLOYMENT_CONFIG` | `app/config/deployments/full.yaml` | Pack selection for `app.main`. See [deployment.md](deployment.md) |
| `UVICORN_RELOAD` | `false` | Read by uvicorn, passed through by `compose.yaml`. `1`, `true` or `yes` runs uvicorn with `--reload`; any other value except `0`, `false` or `no` stops the boot. Off by default because the reload supervisor does not notice a dead worker (#262); see [docker-guide.md](docker-guide.md#hot-reload-opt-in) |
| `WATCHFILES_FORCE_POLLING` | `true` while `UVICORN_RELOAD` is set | Read by the reload watcher. Polling is needed on a Podman machine, whose bind mount sends no file events (#271). Set `false` on Docker Desktop to keep event-based watching |
| `WATCHFILES_POLL_DELAY_MS` | `300` | Read by the reload watcher. Raise it to cut the CPU cost of polling |
| `PRINT_ENV_ON_LOAD` | `false` | Read by `scripts/entrypoint.sh`. `true` prints the container environment at boot. Values of names containing `KEY`, `TOKEN`, `PASS`, `SECRET` or `URL` print as `********`. Off by default because container logs reach more people than `.env` |

Compose and the image set `AGNO_TELEMETRY=false`: agno sends nothing to its servers. `AGNO_DEBUG=true` (read by agno, off unless set in `.env`) logs every prompt, tool call and result, so never set it with real data.

## Integrations

Read by `config/tools.py`.

| Variable | Default | Description |
|---|---|---|
| `PARALLEL_API_KEY` | unset | Bearer token for the Parallel.ai search used by every agent's `query_web` sub-agent. Without it, the keyless rate-limited endpoint is used |
| `SLACK_TOKEN` | unset | Slack bot token (`xoxb-…`). Enables the `ibmi-team` leader's Slack tools and the built-in `slack` toolkit that manifest agents list. An instance credential: every agent that uses `slack` posts as this bot. Store it with `ixora secrets set SLACK_TOKEN` (applies at restart). See [toolkits.md](toolkits.md#built-in-slack) |
| `RAG_API_URL` | `http://rag-api:8000` | Base URL of the RAG retrieval API (compose `rag` profile). From the host, use `http://localhost:8003`. No built-in agent calls it today |
| `RAG_API_TIMEOUT` | `30` | RAG request timeout in seconds. Compose sets `120` |

## Release compose

Each release attaches `compose.yaml` and `example.env` (source: `deploy/` in this repo). They run one instance with Docker or Podman: Postgres (`db`), the API (`api`) and the web UI (`ui`). The ixora CLI does not start, stop or configure it; it connects to the API like any other instance.

```bash
gh release download <tag> -R ixora-ai/ixora -p compose.yaml -p example.env
cp example.env .env                     # set DB_PASS
docker compose up -d                    # or: podman compose up -d
docker compose exec api python -m auth invite admin --role admin
ixora instances add --id local --agentos-url http://127.0.0.1:18000 --invite
```

The host ports default to 18000 for the API, 13000 for the web UI and 15432 for Postgres. The containers listen on 8000, 3000 and 5432. The `ui` service also receives `IXORA_API_PORT`, so a new browser starts on the API's host port.

What the API container receives:

- Every key in `.env` (`env_file`). `DB_PASS` is the only required key.
- Values `compose.yaml` sets, which win over `.env`: `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASS`, `DB_DATABASE`, `WAIT_FOR_DB`, `DATA_DIR=/data`, `RUNTIME_ENV=docker` and `IXORA_AUTH=token`.
- Keys only compose reads: `IXORA_VERSION` (image tag; the release fills in its own), `IXORA_API_PORT`, `IXORA_UI_PORT`, `IXORA_DB_PORT`, `IXORA_PUBLISH_ADDRESS` (default `127.0.0.1`) and `IXORA_DB_IMAGE`.

Models, provider keys, IBM i connections and integration secrets are not environment variables here. Add them with the CLI once it is connected: `ixora models providers add`, `ixora models default`, `ixora connections add`, `ixora secrets set`.

Data lives in two volumes: `db-data` (the database) and `ixora-data` (the vault key the API generates on first boot). As Docker volumes they are named `ixora_db-data` and `ixora_ixora-data`. Back them up together. To upgrade, replace `compose.yaml` with the next release's copy, then run `docker compose pull && docker compose up -d`; migrations run at boot. Before an upgrade from a release on agno 3.2, read [the agno 3.3 upgrade notes](release-notes/agno-3.3.md); from a release on agno 3.3.0, read [the agno 3.3.2 upgrade notes](release-notes/agno-3.3.2.md).

### Install script

Each release also attaches `install.sh` (macOS and Linux) and `install.ps1` (Windows), with `SHA256SUMS` for the release files. The script is the same file in every release. It installs the latest stable release, or the release named with `--version`. It runs the steps above: it checks the machine, installs the `ixora` CLI with npm, downloads `compose.yaml` and `example.env` and checks them against `SHA256SUMS`, writes `.env` with a random `DB_PASS`, starts the instance with `compose up -d --wait`, creates the admin and signs the CLI in.

```bash
curl -fsSL https://github.com/ixora-ai/ixora/releases/latest/download/install.sh | sh
```

```powershell
irm https://github.com/ixora-ai/ixora/releases/latest/download/install.ps1 | iex
```

GitHub never names a prerelease as the latest release, so the `latest` address serves the script of the latest stable release. To install a prerelease, download the script from that release and name the tag:

```bash
curl -fsSL https://github.com/ixora-ai/ixora/releases/download/<tag>/install.sh | sh -s -- --version <tag>
```

```powershell
$env:IXORA_VERSION = '<tag>'; irm https://github.com/ixora-ai/ixora/releases/download/<tag>/install.ps1 | iex
```

The script needs Docker or Podman with compose, already installed and running. It never uses `sudo` or administrator rights, never overwrites an existing `.env`, and asks for no provider key or IBM i credential. Run it again on an installed machine and it starts the instance with the same `.env` and data, and leaves the admin as it is.

| Flag (`install.sh`) | Flag (`install.ps1`) | Environment variable | Does |
|---|---|---|---|
| `--dir <path>` | `-Dir` | `IXORA_DIR` | Folder for `compose.yaml` and `.env`. Default `~/ixora` |
| `--version <tag>` | `-Version` | `IXORA_VERSION` | Release to install. Default: the latest stable release |
| `--runtime docker\|podman` | `-Runtime` | `IXORA_RUNTIME` | Container tool. Default: Docker if it runs, else Podman |
| `--api-port`, `--ui-port`, `--db-port` | `-ApiPort`, `-UiPort`, `-DbPort` | `IXORA_API_PORT`, `IXORA_UI_PORT`, `IXORA_DB_PORT` | Host ports, written to a new `.env` |
| `--no-cli` | `-NoCli` | `IXORA_NO_CLI` | Do not install the CLI |
| `--no-register` | `-NoRegister` | `IXORA_NO_REGISTER` | Do not create the admin or sign the CLI in |
| `--password-stdin` | `-PasswordStdin` | `IXORA_PASSWORD_STDIN` | Read the admin password from standard input |
| `--yes` | `-Yes` | `IXORA_YES` | Answer yes to every question |
| `--upgrade` | `-Upgrade` | | Download the `compose.yaml` of the latest stable release (or `--version`), pull, and start. Keeps `.env` |
| `--uninstall` | `-Uninstall` | | `compose down`. Keeps the data volumes |
| `--purge` | `-Purge` | | With `--uninstall`: also delete the data volumes, after a confirmation |

Pass flags to a piped script after `sh -s --`, for example `curl -fsSL <url> | sh -s -- --api-port 28000`. `irm | iex` takes no flags: set the environment variable first, or download `install.ps1` and run it with flags.

To install without a terminal, download the script first, because `curl | sh` uses standard input for the script itself:

```bash
curl -fsSLO https://github.com/ixora-ai/ixora/releases/latest/download/install.sh
sh install.sh --yes --password-stdin < password.txt
```

Each release also attaches `setup.md`, the same steps written for a coding agent. The agent installs the CLI and starts the instance, then hands the admin step to the person. The prompt that starts it is in the [README](../README.md#option-1-with-a-coding-agent-recommended).

`IXORA_DOWNLOAD_URL` names another place to download `compose.yaml`, `example.env` and `SHA256SUMS` from, such as an internal mirror. It needs `--version`, because the script cannot ask a mirror for the latest release.

## Troubleshooting

- **A variable has no effect (repo stack).** `docker compose restart` reuses the old environment. Run `docker compose up -d agentos-api`.
- **A variable has no effect (release compose).** Run `docker compose up -d api` to recreate the container. Variables `compose.yaml` sets (listed above) cannot be changed from `.env`.
- **Which IBM i user runs a tool call?** The user profile of the connection bound to the agent's profile slot, or of the caller's default connection. The tool envelope's `ran_as` shows it. See [agent-runtime/README.md](agent-runtime/README.md#one-tool-call).
