# System Architecture

## Docker Services

| Service | Port | Image / Entrypoint | Purpose |
|---------|------|--------------------|---------|
| `agentos-db` | 5432 | PostgreSQL + pgvector | Agent sessions, memories, knowledge embeddings |
| `agentos-api` | 8000 | `python -m app.main` | FastAPI/AgentOS backend; runs every IBM i tool call in-process over Mapepire |
| `carbon-ui` | 3000 | Next.js 16 (IBM Carbon Design) | Chat frontend |

The IBM i itself is reached directly from `agentos-api` over the Mapepire WebSocket protocol (port 8076 by default), on stored connections (`ixora connections add`). There is no MCP container in the stack.

### IBM i execution (Mapepire)

`agents/tools/ibmi/backends/mapepire.py` (`MapepireBackend`) is the only execution backend. Each call runs on the connection bound to the calling agent's profile slot (`runtime.resolve.resolve_target`): the slot comes from the stored agent definition, the connection from `ixora.agent_bindings`, and its password from the vault. A slot no binding fills runs on the caller's default connection when the agent is theirs or code-defined; otherwise it is refused (`RUNTIME_PROFILE_UNBOUND`). Every job checks the connection's pinned TLS certificate before sending the password. The wire client lives in `mapepire/` (`connection.py`, `protocol.py`, `pool.py`). See [`agent-runtime/`](agent-runtime/).

- **Pools**: one lazy pool per connection and credential version (`conn:<id>:v<n>`: a password, pin, or JDBC-option change opens a new pool), at most `MAPEPIRE_POOL_MAX_SIZE` jobs each. A background sweeper closes jobs idle longer than `MAPEPIRE_POOL_IDLE_TIMEOUT_SECONDS`, keeping `MAPEPIRE_POOL_MIN_IDLE` (default 1) open; the registry holds at most `MAPEPIRE_MAX_POOLS` pools and evicts the least-recently-used idle one. The lifespan in `app/factory.py` starts the sweeper and drains every pool on shutdown. Pools live in process memory, so the API runs a single uvicorn worker.
- **Deadlines**: `MCP_TOOL_TIMEOUT_SECONDS` (default 30) is the per-request Mapepire deadline.
- **Read-only floor**: each connection's JDBC options (default `access=read call`) are applied to its jobs, so the JDBC driver itself refuses writes (SQLSTATE 42505). On top of that, `require_read_only_sql` in `agents/tools/ibmi/preflight.py` lexically gates `run_sql` / `validate_and_run_sql` and bound YAML statements (first token SELECT/WITH/VALUES — plus CALL on a `read call` connection — single statement, no `FINAL`/`NEW`/`OLD TABLE (...)` data-change reference — the one write shape the driver classifies as a query — and at most 10 000 characters). A connection with `access=all` opens writes and disables the lexical gate; HITL confirmation still applies, and YAML tools marked `readOnly: false` run only through the confirmation-gated `run_write_tool`.
- **Row cap**: `IBMI_MAX_ROWS` (default 1000) truncates ad-hoc SQL and YAML tool results and flags it in `meta`.

## Model Configuration

Models are resolved through a three-level priority chain:

```
agent_models.yaml (per-agent overrides)
        ↓ fallback
Environment variables (IXORA_AGENT_MODEL, IXORA_TEAM_MODEL, IXORA_LEADER_MODEL)
        ↓ fallback
Hardcoded default (claude-sonnet-4-6)
```

One configured model flows to everything by default — standalone agents, team members, and team leaders all inherit `IXORA_AGENT_MODEL` (or `defaults.model`) unless individually overridden.

**`agent_models.yaml`** — Central config at the project root:

```yaml
defaults:
  model: "anthropic:claude-sonnet-4-6"        # Base model — inherited by all
                                               # agents, team members, and leaders
  # team_model: "anthropic:claude-haiku-4-5"  # optional: cheaper team-member override
  # leader_model: "anthropic:claude-opus-4-1" # optional: heavier team-leader override
  embedding_model: "text-embedding-3-small"
  embedding_provider: "openai"

agents:                    # Per-agent overrides (optional)
  ibmi-security-agent:
    model: "anthropic:claude-opus-4-6"
```

The `get_model()` function in `agents/base.py` resolves this chain. Pass `team=True` for the team-member variant, or `leader=True` for the team-leader variant — both inherit the base default unless separately overridden.

### OpenAI-Compatible Endpoints

To point `openai:*` models at a self-hosted OpenAI-protocol server (vLLM, LiteLLM, LocalAI, llama.cpp, Ollama's OpenAI shim, Azure OpenAI, etc.) instead of `api.openai.com`, set:

```bash
IXORA_OPENAI_BASE_URL=http://host.docker.internal:8080/v1
IXORA_AGENT_MODEL=openai:your-model-name
IXORA_TEAM_MODEL=openai:your-model-name
# OPENAI_API_KEY=                    # optional; leave blank for endpoints without auth
# IXORA_MODEL_PROVIDER=openai-compatible   # informational flag (read by ixora-cli's `config` output)
```

`get_model()` applies two conditions before overriding the base URL:

1. `IXORA_OPENAI_BASE_URL` is non-empty after `.strip()` (whitespace-only collapses to empty and falls through).
2. The resolved model id starts with `openai:`.

When both hold, `get_model()` constructs `OpenAIChat(id=..., base_url=..., api_key=...)` directly. The API key falls back to `"sk-not-required"` when `OPENAI_API_KEY` is empty, so endpoints without auth Just Work.

**Scope of the override**:

- Chat completions from agents and team members route through the custom base URL.
- Embeddings (`OpenAIEmbedder` in `get_embedder()`) do **not** read `IXORA_OPENAI_BASE_URL` and continue to hit `api.openai.com`. If you need fully offline embeddings, change `embedding_provider` in `agent_models.yaml` and supply your own embedder implementation.
- Non-`openai:*` models (e.g., `anthropic:*`, `google:*`, `ollama:*`) are unaffected — the gate lets Agno's native factory handle them.

**Container networking**: from inside the `agentos-api` container, use `host.docker.internal` (macOS/Windows Docker Desktop) or the host bridge IP (Linux) to reach a server running on the host. The base URL should include the API version path (e.g., `/v1`) — most OpenAI-compatible servers require it.

## Tool Pipeline

```
tools/*.yaml              # Human-authored SQL tool definitions (ibmi-mcp-server YAML format)
       |
       v
parse_mcp_tools.py        # YAML → JSON compiler (run manually after edits)
       |
       v
tools/toolsets.json        # Machine-readable toolset registry (backend-independent)
       |
       v
ixora_tools(["performance"]) # agents/utils/toolsets.py — returns a scoped IBMiToolkit
       |
       v
IBMiToolkit (agno Toolkit)   # agents/tools/ibmi/toolkit.py — preflight, scope, envelope
       |
       v
MapepireBackend            # agents/tools/ibmi/backends/mapepire.py — in-process, port 8076
```

Tool YAML files define toolsets by domain (e.g., `performance`, `security_all`, `job_management`) in the `ibmi-mcp-server` YAML format (schema: `tools/sql-tools-config.schema.json`); the API binds and executes them in-process. A tool may name the manifest profile slot it runs under (`profile:`); `enabled: false` hides a tool. Parameter constraints (`enum`, `min`/`max`, `minLength`/`maxLength`, `pattern`, `itemType`; arrays expand to `IN (?, ?, ?)`) are enforced before the statement is sent. Each agent includes only the toolsets it needs. Every agent also gets the toolkit's fixed surface: `validate_and_run_sql`, `validate_sql`, `run_cl`, `discover_services`, `list_schemas`, `list_tables`, `list_columns`, `list_related`, and `describe` (`run_sql` exists but is not registered; the LLM-facing SQL entry is the validated, confirmation-gated one). Module map and error codes: [`agents/tools/ibmi/README.md`](../agents/tools/ibmi/README.md).

## Storage

**PostgreSQL + pgvector** handles all persistent state:

- **Agent sessions** — Conversation history, stored per agent ID (`agno_sessions`)
- **Run history** — One row per run in `agno_runs`; agno 3.0 moved it out of `agno_sessions.runs`, which stays behind as a backup until `PostgresDb.cleanup_legacy_runs_column()` is run by hand
- **Agentic memory** — Auto-extracted facts from conversations
- **Knowledge embeddings** — PgVector hybrid search (semantic + keyword) for the shared IBM i knowledge base
- **Learning stores** — Decision logs, entity memory, system profile (team-level)

Connection is built from `DB_*` env vars in `db/url.py`, with a factory in `db/session.py`. Each agent/knowledge base uses isolated table names sharing the same PostgreSQL instance.

### Boot migration

`db/migrate.py:migrate_databases()` runs from `app/main.py` and `app/multi_main.py` before the first `create_agent_os()` — AgentOS creates its tables on construction, and a 3.0 `PostgresDb` refuses to open a table still in the 2.x shape. It covers three things agno does not:

1. agno's `MigrationManager` over the main database.
2. The same manager, `table_type="knowledge"`, over each knowledge base's own `*_contents` database — `security_knowledge_contents`, `user_knowledge_contents`, `ibmi_learned_knowledge_contents`. Agno's `POST /databases/all/migrate` walks only the session databases (`os.dbs`); contents databases are tracked separately (`os.knowledge_dbs`), so that route never reaches them.
3. A `user_id` column + index on each PgVector table (`security_knowledge`, `user_knowledge`, `ibmi_learned_knowledge`). Agno migrates metadata tables only and leaves vector stores to the operator.
4. Ixora's own tables: the platform skills store `ixora_skills` (`IF NOT EXISTS` DDL from `skills/store.py`), and the `ixora` schema (`db/tables.py:ensure_ixora_tables()`): missing tables, then each column added after its table's first release, in place (`ADD COLUMN IF NOT EXISTS`), so an existing database keeps its rows. `app/main.py` then seeds the repo's `.skills/` tree into the skills store as builtin rows — see [`skills.md`](skills.md).

Migrated metadata tables are stamped in `ai.agno_schema_versions`, and the vector DDL is `IF NOT EXISTS`, so the call is a no-op on an already-migrated or fresh stack. A failed migration stays unstamped and re-runs on the next boot; exceptions propagate rather than serving 500s behind a green `/health`.

If boot fails with `ScheduleDuplicateNamesError`, 3.0's per-owner unique schedule-name index cannot be built over pre-existing duplicates. Find them with `SELECT name, count(*) FROM ai.agno_schedules GROUP BY name HAVING count(*) > 1`, resolve via `ixora schedules update|delete`, and restart.

**DuckDB** — Previously used by the Pal agent (now archived).

## Authentication

With `IXORA_AUTH=token` (the default), people sign in with a password or a one-time code and receive a sign-in key (`ixp_…`), which they exchange at `POST /auth/token` for a 15-minute HS256 access JWT. Machines use agno service accounts (`agno_pat_…`), minted by a person and acting for that person on IBM i. `AgentOS(authorization=True)` verifies both, with signing keys derived from the vault keyring, and enforces agno's route scopes with user isolation on. `IXORA_AUTH=none` (local development only) runs every request as the built-in `local` admin. The laptop CLI registers the admin's bootstrap sign-in key by its SHA-256 (`IXORA_ADMIN_TOKEN_SHA256`); operators without the CLI run `python -m auth invite <name> --role admin` in the container.

Middleware, outermost first:

```
MCPRouting → TrailingSlash → agno AuthMiddleware → CORS → CallerMiddleware
  → DefinitionGuard → RunGuard → routes
```

agno's `AuthMiddleware` verifies the credential and checks agno's route scopes. `CallerMiddleware` (`auth/caller.py`) resolves the ixora principal (the person; for a service account, its owner with `via="sa:<name>"`), checks the scopes of ixora's own routes (`auth/scopes.py`), refuses unmapped routes to non-admins, and guards service-account minting. `restore_wildcard_cors` moves CORS outermost when `CORS_ORIGINS=*`. Under `app/multi_main.py`, the caller middleware and the guards sit on each mounted instance; the parent keeps CORS only.

IBM i credentials are not part of authentication. A principal stores connections (`ixora connections add`: host, user profile, password in the vault, pinned TLS certificate) and binds them to agents' profile slots (`ixora agents bind`); only a connection's owner may bind it. A principal's default connection (their first, or `ixora connections default <name>`) fills the unbound slots of the agents they applied and of code-defined agents, for them only. `POST /agents/{id}/runs` for an agent with a slot neither fills is refused with `409 profile_unbound`; scheduled runs use bindings only (`409 bindings_required`).

Refusals from ixora's routes are `{"detail": "<message>", "error_id": "<code>"}`. Full documentation: [`auth/README.md`](../auth/README.md), [`agent-runtime/`](agent-runtime/).

## Entry Points

### `app/main.py` — AgentOS API

Creates an `AgentOS` instance from `app/config/deployments/full.yaml` (or `IAASSIST_DEPLOYMENT_CONFIG`) via `app/factory.py`. Exposes agents, teams, and workflows as a FastAPI app with tracing. The lifespan also starts the Mapepire pool sweeper and drains the pools on shutdown.

### `app/packs/` — Component Registry

Single source of truth for what deployable components exist — agents, teams, workflows, and knowledge, declared as packs under `app/packs/`. `app/factory.py` loads the selected packs at startup, resolving dependencies and mounting components into AgentOS. To add a component, copy the shape of an existing pack entry.

### `cli.py` — Interactive CLI

Provides a REPL and one-shot mode for running any agent locally. IBM i calls use the same in-process Mapepire backend and the connection bound to the agent (`ixora agents bind`), read from the stack's database.

```bash
uv run python cli.py --list              # List all agents/teams/workflows
uv run python cli.py --agent text2sql    # Interactive REPL
```

### `app/config/app.yaml` — UI Configuration

Defines quick-prompt suggestions displayed in the Agent UI frontend.

### `app/config/deployments/full.yaml` — Deployment Selection

Selects which packs are deployed to AgentOS. Dependencies are resolved automatically by `app/factory.py` when it loads the packs.

## Directory Structure

```
ixora/
├── agents/
│   ├── base.py                         # Defaults, model config helpers
│   ├── config.py                       # Agent constants (model IDs, tool lists)
│   ├── instructions/                   # Markdown mission files per agent
│   │   ├── ibmi-security-agent.md
│   │   ├── ibmi-system-health.md
│   │   ├── ibmi-db-explorer.md
│   │   ├── ibmi-db-performance.md
│   │   ├── ibmi-work-management.md
│   │   ├── ibmi-system-config.md
│   │   ├── ibmi-sql-service-guide.md
│   │   ├── ibmi-text2sql.md
│   │   └── ibmi-knowledge-agent.md
│   ├── tools/
│   │   └── ibmi/                       # IBMiToolkit + Mapepire backend (see its README)
│   ├── utils/
│   │   ├── common.py                   # Shared instruction blocks, build_instructions()
│   │   ├── toolsets.py                 # ixora_tools(), collect_tools()
│   │   └── web_context.py              # web_tools(), web_instructions() — Parallel.ai sub-agent
│   ├── ibmi_agent.py                   # IBM i Agent (generalist)
│   ├── ibmi_security_agent.py          # IBM i Security Agent
│   ├── ibmi_sysadmin_agent.py          # IBM i Sys Admin Agent (jobs, perf, PTFs, CVEs)
│   ├── ibmi_knowledge_agent.py         # IBM i Knowledge Agent (User Documents + web)
│   └── ibmi_studio_agent.py            # IBM i Studio Agent (env-gated)
├── teams/
│   └── ibmi_team.py                    # Coordinator team (IBM i specialists)
├── workflows/
│   ├── security_assessment.py          # 5-step security assessment pipeline
│   └── agents/                         # Workflow-scoped agents
│       ├── security_analyst.py
│       └── security_devils_advocate.py
├── knowledge/
│   └── security/                       # Curated security knowledge base
├── tools/
│   ├── *.yaml                          # SQL tool definitions (ibmi-mcp-server YAML format)
│   └── toolsets.json                   # Compiled tool registry
├── mapepire/                           # Mapepire WebSocket client: connection, protocol, pool
├── app/
│   ├── main.py                         # AgentOS entry point
│   ├── factory.py                      # create_agent_os() factory
│   ├── packs/                          # Pack-based component registry (source of truth)
│   └── config/
│       ├── app.yaml                    # UI prompt suggestions
│       ├── instances.yaml              # Multi-instance mount config
│       └── deployments/
│           └── full.yaml               # Deployed component selection
├── learning/                           # Learning infrastructure (factory, knowledge, schemas)
├── auth/                               # Principals, sign-in, access JWTs, caller middleware
├── vault/                              # AES-256-GCM secrets, keyring file, audit
├── connections/                        # Stored IBM i sign-ons (password in the vault)
├── runtime/                            # Bindings, model wiring, target resolution, run guard
├── db/                                 # PostgreSQL connection management
├── _archive/                           # Experimental agents, teams, workflows
├── agent_models.yaml                   # Model configuration
├── cli.py                              # CLI runner
└── carbon-ui/                          # Next.js 16 frontend (IBM Carbon Design)
```
