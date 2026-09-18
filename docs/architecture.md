# System Architecture

## Docker Services

| Service | Port | Image / Entrypoint | Purpose |
|---------|------|--------------------|---------|
| `agentos-db` | 5432 | PostgreSQL + pgvector | Agent sessions, memories, knowledge embeddings |
| `agentos-api` | 8000 | `python -m app.main` | FastAPI/AgentOS backend |
| `ibmi-mcp-server` | 3010 | `ghcr.io/ibm/ibmi-mcp-server` | MCP tool server connecting to IBM i |
| `carbon-ui` | 3000 | Next.js 16 (IBM Carbon Design) | Chat frontend |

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
tools/*.yaml              # Human-authored MCP tool definitions
       |
       v
parse_mcp_tools.py        # YAML → JSON compiler (run manually after edits)
       |
       v
tools/toolsets.json        # Machine-readable toolset registry
       |
       v
ixora_tools(["performance"]) # agents/utils/toolsets.py — wired via collect_tools()
       |
       v
MCPTools(url=..., include_tools=[...])   # Agno MCP client
       |
       v
ibmi-mcp-server:3010/mcp  # Executes tools against IBM i
```

Tool YAML files define toolsets by domain (e.g., `performance`, `security_all`, `job_management`). Each agent includes only the toolsets it needs. All agents also get `execute_sql`, `validate_query`, and `describe_sql_object` as fallback SQL tools.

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
4. Ixora's own tables, via `ensure_ixora_tables()`: the platform skills store `ixora_skills` (`IF NOT EXISTS` DDL from `skills/store.py`, public schema next to `api_keys`). `app/main.py` then seeds the repo's `.skills/` tree into it as builtin rows — see [`skills.md`](skills.md).

Migrated metadata tables are stamped in `ai.agno_schema_versions`, and the vector DDL is `IF NOT EXISTS`, so the call is a no-op on an already-migrated or fresh stack. A failed migration stays unstamped and re-runs on the next boot; exceptions propagate rather than serving 500s behind a green `/health`.

If boot fails with `ScheduleDuplicateNamesError`, 3.0's per-owner unique schedule-name index cannot be built over pre-existing duplicates. Find them with `SELECT name, count(*) FROM ai.agno_schedules GROUP BY name HAVING count(*) > 1`, resolve via `ixora schedules update|delete`, and restart.

**DuckDB** — Previously used by the Pal agent (now archived).

## Authentication

Auth is off by default — no configuration needed for local development. Two independent layers:

1. **API Key Auth** (`AUTH_ENABLED=true`) — Requires `Authorization: Bearer ixr_<token>` on every request. Keys are SHA-256 hashed in PostgreSQL.
2. **Multi-User IBM i Auth** (`MCP_AUTH_MODE=ibmi`) — Each API key holder registers their own IBM i connections. The middleware resolves credentials per request, acquires MCP Bearer tokens via RSA+AES-256-GCM encrypted exchange, and injects them into tool calls via context variables.

```
Request --> APIKeyAuthMiddleware --> Resolve Connection --> MCP Token --> Agent
              |                           |
              +-- AUTH_ENABLED=false?      +-- MCP_AUTH_MODE=none?
              |   pass through            |   use shared .env creds
              +-- validate key            +-- decrypt, encrypt, POST /api/v1/auth
```

Key modules: `auth/middleware.py` (orchestration), `auth/mcp_tokens.py` (RSA flow), `auth/connections.py` (CRUD), `agents/utils/lazy_mcp.py` (deferred MCP connect).

Full documentation: [`auth/README.md`](../auth/README.md)

## Entry Points

### `app/main.py` — AgentOS API

Creates an `AgentOS` instance from `app/config/deployments/full.yaml` (or `IAASSIST_DEPLOYMENT_CONFIG`) via `app/factory.py`. Exposes agents, teams, and workflows as a FastAPI app with tracing and an MCP server endpoint.

### `app/packs/` — Component Registry

Single source of truth for what deployable components exist — agents, teams, workflows, and knowledge, declared as packs under `app/packs/`. `app/factory.py` loads the selected packs at startup, resolving dependencies and mounting components into AgentOS. To add a component, copy the shape of an existing pack entry.

### `cli.py` — Interactive CLI

Provides a REPL and one-shot mode for running any agent locally. Overrides `MCP_URL` to `http://localhost:3010/mcp` for local development.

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
│   ├── ibmi_team.py                    # Coordinator team (9 specialists)
│   └── multi_system_security.py        # Dynamic multi-system security team
├── workflows/
│   ├── security_assessment.py          # 5-step security assessment pipeline
│   └── agents/                         # Workflow-scoped agents
│       ├── security_analyst.py
│       └── security_devils_advocate.py
├── knowledge/
│   └── security/                       # Curated security knowledge base
├── tools/
│   ├── *.yaml                          # MCP tool definitions
│   └── toolsets.json                   # Compiled tool registry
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
├── auth/                               # API key + multi-user IBM i auth
├── db/                                 # PostgreSQL connection management
├── _archive/                           # Experimental agents, teams, workflows
├── agent_models.yaml                   # Model configuration
├── cli.py                              # CLI runner
└── carbon-ui/                          # Next.js 16 frontend (IBM Carbon Design)
```
