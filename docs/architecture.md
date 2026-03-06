# System Architecture

## Docker Services

| Service | Port | Image / Entrypoint | Purpose |
|---------|------|--------------------|---------|
| `agentos-db` | 5432 | PostgreSQL + pgvector | Agent sessions, memories, knowledge embeddings |
| `agentos-api` | 8000 | `python -m app.main` | FastAPI/AgentOS backend |
| `ibmi-mcp-server` | 3010 | `ghcr.io/ibm/ibmi-mcp-server` | MCP tool server connecting to IBM i |
| `agent-ui` | 3000 | Next.js 15 | Chat frontend |

## Model Configuration

Models are resolved through a three-level priority chain:

```
agent_models.yaml (per-agent overrides)
        ↓ fallback
Environment variables (IXORA_AGENT_MODEL, IXORA_TEAM_MODEL)
        ↓ fallback
Hardcoded defaults (claude-sonnet-4-6, claude-haiku-4-5)
```

**`agent_models.yaml`** — Central config at the project root:

```yaml
defaults:
  model: "anthropic:claude-sonnet-4-6"        # Main agents
  team_model: "anthropic:claude-haiku-4-5"    # Team member variants
  embedding_model: "text-embedding-3-small"
  embedding_provider: "openai"

agents:                    # Per-agent overrides (optional)
  ibmi-text2sql:
    model: "openai:gpt-4o"
```

The `get_model()` function in `agents/base.py` resolves this chain. Pass `team=True` to get the team model variant.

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
get_toolset("perf")        # agents/utils/tools.py — returns tool name list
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

- **Agent sessions** — Conversation history, stored per agent ID
- **Agentic memory** — Auto-extracted facts from conversations
- **Knowledge embeddings** — PgVector hybrid search (semantic + keyword) for the shared IBM i knowledge base
- **Learning stores** — Decision logs, entity memory, system profile (team-level)

Connection is built from `DB_*` env vars in `db/url.py`, with a factory in `db/session.py`. Each agent/knowledge base uses isolated table names sharing the same PostgreSQL instance.

**DuckDB** — Used only by the Pal agent for local structured data (`/data/pal.db`).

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

Creates an `AgentOS` instance from `app/config/deployments/full.yaml` (or `IAASSIST_DEPLOYMENT_CONFIG`) with dependency-aware selection of agents, teams, workflows, and knowledge bases. Exposes them as a FastAPI app with tracing and an MCP server endpoint.

### `cli.py` — Interactive CLI

Provides a REPL and one-shot mode for running any agent locally. Overrides `MCP_URL` to `http://localhost:3010/mcp` for local development.

```bash
python cli.py --list                    # List all agents/teams/workflows
python cli.py --agent text2sql          # Interactive REPL
python cli.py --agent wf-performance    # Run a workflow
```

### `app/config/app.yaml` — UI Configuration

Defines quick-prompt suggestions displayed in the Agent UI frontend.

### `app/config/deployments/full.yaml` — Deployment Selection

Defines which agents, teams, and workflows are deployed to AgentOS. Dependencies are resolved automatically by `app/deployment.py`.

## Directory Structure

```
ixora/
├── agents/
│   ├── base.py                         # Defaults, model config, tool helpers
│   ├── utils/
│   │   ├── common.py                   # Shared instruction blocks
│   │   └── tools.py                    # get_toolset() / get_toolsets()
│   ├── learn/
│   │   ├── helpers.py                  # get_agent_learning(), get_team_learning()
│   │   ├── knowledge.py                # Shared PgVector knowledge base
│   │   └── system_profile_store.py     # IBMiSystemProfileStore
│   ├── performance_agent.py            # Example: one agent file
│   └── ...                             # 15 more agent files
├── teams/
│   ├── ibmi_team.py                    # Master triage team
│   ├── security_team.py                # Sub-team: security
│   ├── operations_team.py              # Sub-team: operations
│   ├── database_team.py                # Sub-team: database
│   └── navigation_team.py             # Sub-team: navigation
├── workflows/
│   ├── performance_investigation.py    # 4-step bottleneck triage
│   ├── security_compliance.py          # Parallel audit + remediation
│   └── system_health_check.py          # Parallel health → report card
├── tools/
│   ├── *.yaml                          # MCP tool definitions
│   └── toolsets.json                   # Compiled tool registry
├── app/
│   ├── main.py                         # AgentOS entry point
│   ├── deployment.py                   # Deployment registry + dependency resolver
│   └── config/
│       ├── app.yaml                    # UI prompt suggestions
│       ├── instances.yaml              # Multi-instance mount config
│       └── deployments/
│           ├── full.yaml               # Admin-selected deployed components (all)
│           ├── triage.yaml             # Triage instance deployment
│           ├── operations.yaml         # Operations instance deployment
│           ├── security.yaml           # Security instance deployment
│           └── data-platform.yaml      # Data Platform instance deployment
├── auth/
│   ├── middleware.py                    # API key + MCP connection resolution
│   ├── service.py                      # API key CRUD
│   ├── connections.py                  # IBM i connection CRUD
│   ├── mcp_tokens.py                   # RSA+AES credential exchange
│   ├── encryption.py                   # Fernet credential encryption
│   ├── cli.py                          # uv run apikeys
│   ├── connections_cli.py              # uv run connections
│   └── docs/                           # Auth documentation
├── db/
│   ├── url.py                          # Connection URL builder
│   └── session.py                      # PostgresDb factory
├── agent_models.yaml                   # Model configuration
├── cli.py                              # CLI runner
└── agent-ui/                           # Next.js frontend
```
