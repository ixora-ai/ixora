# Contributing to Ixora

This guide is written for internal IBM team members and AI agents working on the ixora codebase. It covers architecture orientation, local setup, testing, and development conventions.

---

## Architecture Overview

Ixora is a multi-agent AI solution for IBM i systems built on the **Agno AgentOS** framework. It provides specialized agents for Db2/i database queries, system performance monitoring, security auditing, PTF management, and personal knowledge management. The stack is Python 3.12+ (FastAPI backend via AgentOS), a Next.js 15 frontend, PostgreSQL with pgvector for session storage and embeddings, and an IBM i MCP tool server.

Services connect in a linear pipeline: the browser-based **agent-ui** sends requests to the **agentos-api** (FastAPI), which routes them to the appropriate agent. Agents call IBM i tools through the **ibmi-mcp-server** (Node.js, Mapepire protocol), which executes operations on the target IBM i system. The **agentos-db** (PostgreSQL + pgvector) stores sessions, memory, and vector embeddings. Optional services include the **rag-api** and **opensearch** for knowledge-base retrieval, and the **system-ui** admin dashboard for managing API keys and IBM i connections.

Each agent is identified by an `AGENT_ID` constant (e.g., `ibmi-sql-services`), accesses IBM i tools via MCP toolsets, and composes its instructions from shared blocks (guardrails, formatting, learning protocols) using `build_instructions()`. Agents are registered in `app/registry.py`, which the deployment system reads to resolve dependencies and load components into AgentOS at startup.

### Service Flow

```
agent-ui (3000) --> agentos-api (8000) --> ibmi-mcp-server (3010) --> IBM i
                       |         |
                  agentos-db   rag-api (8003) --> opensearch (9200)
                    (5432)
```

### Services

| Service | Port | Profile | Purpose |
|---------|------|---------|---------|
| `agentos-db` | 5432 | — | PostgreSQL + pgvector (sessions, memory, embeddings) |
| `ibmi-mcp-server` | 3010 | — | IBM i MCP tool server (Node.js) |
| `agentos-api` | 8000 | — | FastAPI/AgentOS backend |
| `agent-ui` | 3000 | — | Next.js frontend |
| `system-ui` | 3001 | `auth` | Admin dashboard (connections, API keys) |
| `opensearch` | 9200 | `rag` | Full-text + vector search engine |
| `rag-api` | 8003 | `rag` | RAG retrieval API |

<details>
<summary>Internals: registry, model config, tool pipeline</summary>

### Component Registry

The **component registry** (`app/registry.py`) is the single source of truth for what deployable components exist. The deployment config (`app/config/deployments/full.yaml`) controls which components are loaded at startup. When `agents: all` is set, every registered agent is loaded; otherwise, only the listed agents (plus their dependency closures) are activated.

The registry tracks four component kinds: `agents`, `teams`, `workflows`, and `knowledge`. Each has a `ComponentSpec` containing its key, module path, export attribute, and dependency references. Dependencies are resolved transitively at startup — if you deploy a team, all its member agents and their knowledge bases are loaded automatically.

### Model Configuration Hierarchy

Model selection follows a three-tier priority:

1. **Per-agent override** — `app/config/agent_models.yaml` can specify `model` and `team_model` for any agent by its `AGENT_ID`
2. **Environment variables** — `DEFAULT_MODEL_ID` and `DEFAULT_TEAM_MODEL_ID` (defaults: `anthropic:claude-sonnet-4-5` and `anthropic:claude-haiku-4-5`)
3. **Hardcoded defaults** in `agents/base.py` — used when neither of the above is set

The `get_model()` function in `agents/base.py` resolves this chain and returns an Agno model instance.

### Tool Pipeline

Tools flow through a compile-and-serve pipeline:

1. **YAML definitions** in `tools/*.yaml` — human-readable tool specifications organized by domain
2. **`parse_mcp_tools.py`** compiles all YAML files into `tools/toolsets.json` — the machine-readable tool registry
3. **`mcp_tools()` factory** in `agents/utils/toolsets.py` — agents reference toolsets by name or individual tools by name; the factory reads `toolsets.json` and creates MCP tool connections
4. **`collect_tools()`** — aggregates multiple tool sources and filters out `None` entries (so optional tools like Exa are safe to include unconditionally)

After editing any `tools/*.yaml` file, always run: `uv run python parse_mcp_tools.py`

### Further Reading

- [`docs/architecture.md`](docs/architecture.md) — full system architecture
- [`docs/agents.md`](docs/agents.md) — agent pattern, instructions, inventory
- [`docs/teams.md`](docs/teams.md) — team coordination and routing

</details>
