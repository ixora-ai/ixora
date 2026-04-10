# Contributing to Ixora

This guide is written for internal IBM team members and AI agents working on the ixora codebase. It covers architecture orientation, local setup, testing, and development conventions.

---

## Architecture Overview

Ixora is a multi-agent AI solution for IBM i systems built on the **Agno AgentOS** framework. It provides specialized agents for Db2/i database queries, system performance monitoring, security auditing, PTF management, and personal knowledge management. The stack is Python 3.12+ (FastAPI backend via AgentOS), a Next.js 16 frontend (IBM Carbon Design System), PostgreSQL with pgvector for session storage and embeddings, and an IBM i MCP tool server.

Services connect in a linear pipeline: the browser-based **carbon-ui** sends requests to the **agentos-api** (FastAPI), which routes them to the appropriate agent. Agents call IBM i tools through the **ibmi-mcp-server** (Node.js, Mapepire protocol), which executes operations on the target IBM i system. The **agentos-db** (PostgreSQL + pgvector) stores sessions, memory, and vector embeddings. Optional services include the **rag-api** and **opensearch** for knowledge-base retrieval, and the **system-ui** admin dashboard for managing API keys and IBM i connections.

Each agent is identified by an `AGENT_ID` constant (e.g., `ibmi-system-health`), accesses IBM i tools via MCP toolsets, and composes its instructions from shared blocks (guardrails, formatting, learning protocols) using `build_instructions()`. Agents are registered in `app/registry.py`, which the deployment system reads to resolve dependencies and load components into AgentOS at startup.

### Service Flow

```
carbon-ui (3000) --> agentos-api (8000) --> ibmi-mcp-server (3010) --> IBM i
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
| `carbon-ui` | 3000 | — | Next.js 16 frontend (IBM Carbon Design) |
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
2. **Environment variables** — `DEFAULT_MODEL_ID` and `DEFAULT_TEAM_MODEL_ID` (defaults: `anthropic:claude-sonnet-4-6` and `anthropic:claude-haiku-4-5`)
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

---

## Quickstart

### Prerequisites

- **Docker** (or Podman)
- **Anthropic API key** (`ANTHROPIC_API_KEY`)
- **IBM i system** with Mapepire enabled (`DB2i_HOST`, `DB2i_USER`, `DB2i_PASS`)

### Setup

```bash
# 1. Clone and enter the repo
git clone https://github.com/ibmi-agi/ixora.git && cd ixora

# 2. Create .env from the example and fill in your credentials
cp example.env .env
# Edit .env: set ANTHROPIC_API_KEY, DB2i_HOST, DB2i_USER, DB2i_PASS

# 3. Start all core services
docker compose up -d

# 4. Verify the API is healthy
curl http://localhost:8000/health

# 5. Open the UI
open http://localhost:3000
```

### Connect carbon-ui to the API

Click the endpoint selector in the top bar, press `+`, enter `localhost:8000`, and select it.

### Connect os.agno.com (remote UI)

Your machine must be reachable from the browser (use your LAN IP, not `localhost`).

1. On [os.agno.com](https://os.agno.com): add endpoint `http://<your-ip>:8000`
2. Set CORS in `.env`: `CORS_ORIGINS=https://os.agno.com` (or `*` for dev)
3. Restart: `docker compose restart agentos-api`

<details>
<summary>Environment variables and compose profiles</summary>

### Environment Variable Reference

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `ANTHROPIC_API_KEY` | Yes | — | Anthropic API key for Claude models |
| `DB2i_HOST` | Yes | — | IBM i hostname or IP |
| `DB2i_USER` | Yes | — | IBM i user profile |
| `DB2i_PASS` | Yes | — | IBM i password |
| `DB_HOST` | No | `localhost` | PostgreSQL host |
| `DB_PORT` | No | `5432` | PostgreSQL port |
| `DB_USER` | No | `ai` | PostgreSQL user |
| `DB_PASS` | No | `ai` | PostgreSQL password |
| `DB_DATABASE` | No | `ai` | PostgreSQL database name |
| `EXA_API_KEY` | No | — | Exa API key (enables web search tool) |
| `CORS_ORIGINS` | No | `*` | Comma-separated allowed origins |
| `RAG_API_URL` | No | `http://localhost:8003` | RAG API endpoint |
| `RAG_API_TIMEOUT` | No | `120` | RAG API request timeout (seconds) |
| `RUNTIME_ENV` | No | `prd` | Runtime environment identifier |
| `DATA_DIR` | No | `/data` | Persistent data directory |

### Compose Profiles

| Profile | Services Added | Use Case |
|---------|----------------|----------|
| *(default)* | agentos-db, ibmi-mcp-server, agentos-api, carbon-ui | Core development and testing |
| `auth` | + system-ui (3001) | Admin dashboard for connections and API keys |
| `rag` | + opensearch (9200), rag-api (8003) | Knowledge base retrieval |
| `multi` | + agentos-api-multi (8100) | Secondary API server instance |

Start a profile with:
```bash
docker compose --profile rag up -d
```

Combine profiles:
```bash
docker compose --profile rag --profile auth up -d
```

</details>

---

## Testing with Auth

By default, ixora runs with **no authentication** — all API requests pass through without credentials, and agents use the shared IBM i connection from `.env`. To test with authentication (API keys and per-user IBM i connections), layer the auth compose file on top.

### Enable Auth

```bash
# 1. Generate RSA keys, Fernet encryption key, and master API key
uv run setup-auth

# 2. Start with auth enabled
docker compose -f compose.yaml -f compose.auth.yaml up -d

# 3. Create a dev API key
uv run apikeys create --name "dev"
# Save the ixr_... token from the output

# 4. Test authenticated access
curl -H "Authorization: Bearer ixr_XXX..." http://localhost:8000/health

# 5. Verify unauthenticated requests are rejected (expect 401)
curl http://localhost:8000/health
```

<details>
<summary>Multi-user connections, system-ui, auth env vars, comparison table</summary>

### Multi-User IBM i Connections

When `MCP_AUTH_MODE=ibmi`, each user can have their own IBM i connection. Credentials are encrypted at rest (AES-256-GCM) and transmitted to the MCP server via RSA-encrypted tokens.

```bash
# Create a named connection
uv run connections create --name "Production" --host ibmi.example.com --user MYUSER --default

# Test connectivity
uv run connections test <connection-id>
```

Per-request connection selection is done via the `X-System-Connection` header containing a connection ID.

### System UI (Admin Dashboard)

```bash
docker compose -f compose.yaml -f compose.auth.yaml --profile auth up -d
```

Open `http://localhost:3001` to manage API keys and IBM i connections through a web interface.

### Auth Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `AUTH_ENABLED` | `false` | Enable API key authentication |
| `AUTH_MASTER_KEY` | — | Admin API key (required when auth enabled) |
| `AUTH_ENCRYPTION_KEY` | — | Fernet key for encrypting stored credentials |
| `MCP_AUTH_MODE` | `none` | `none` = shared creds from `.env`; `ibmi` = per-user connections |
| `IBMI_HTTP_AUTH_ENABLED` | `false` | Enable HTTP-level auth on MCP server |
| `CORS_ORIGINS` | `*` | Comma-separated allowed origins |

### Auth Mode Comparison

| | No Auth | API Key Only | Multi-User |
|---|---------|-------------|------------|
| **Setup** | `docker compose up -d` | `uv run setup-auth` + auth compose | + `uv run connections create` |
| **Request header** | None | `Authorization: Bearer ixr_...` | + `X-System-Connection: <id>` |
| **MCP credentials** | Shared from `.env` | Shared from `.env` | Per-user encrypted connections |
| **Use case** | Local dev, demos | Shared team server | Production multi-tenant |

### Further Reading

- [`auth/README.md`](auth/README.md) — full authentication documentation

</details>

---

## Testing the RAG Pipeline

The RAG (Retrieval-Augmented Generation) pipeline adds a curated IBM i knowledge base that agents can query for documentation context. It runs OpenSearch with vector embeddings and a retrieval API.

### Setup and Verification

```bash
# 1. Download the knowledge base snapshot (~917 MB)
./scripts/download-kb.sh

# 2. Start RAG services alongside the core stack
docker compose --profile rag up -d

# 3. Wait for OpenSearch initialization to complete
docker compose logs -f opensearch-init

# 4. Check RAG API health
curl http://localhost:8003/health

# 5. Test retrieval
curl -X POST http://localhost:8003/retrieve \
  -H "Content-Type: application/json" \
  -d '{"query": "What is a job queue?", "top_k": 3}'

# 6. Test in UI: select the IBM i Knowledge Agent and ask a question
```

<details>
<summary>RAG API endpoints, troubleshooting, architecture</summary>

### RAG API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/retrieve` | Primary retrieval — semantic search with top_k results |
| `POST` | `/search/keyword` | Keyword-based full-text search |
| `POST` | `/search/hybrid` | Combined semantic + keyword search |
| `POST` | `/headings` | List all document headings/sections |
| `GET` | `/document/{id}/outline` | Get document structure outline |
| `GET` | `/chunk/{id}` | Retrieve a specific chunk by ID |
| `GET` | `/chunk/{id}/neighbors` | Get surrounding chunks for context |
| `GET` | `/document/{id}/section/{section_id}` | Retrieve a specific document section |
| `POST` | `/document/{id}/search` | Search within a specific document |
| `POST` | `/search/advanced` | Advanced search with filters and options |
| `GET` | `/health` | Health check |

### Troubleshooting

**Snapshot not found**: Run `./scripts/download-kb.sh` to download the pre-built OpenSearch snapshot. The index is restored automatically on first startup.

**OpenSearch unhealthy**: Check `docker compose logs opensearch` for errors. OpenSearch requires at least 2 GB of available memory. On macOS, increase Docker Desktop memory allocation if needed.

**RAG API cannot connect to OpenSearch**: Ensure OpenSearch is fully healthy before the RAG API starts. Run `docker compose logs opensearch-init` to verify the initialization completed. If the RAG API started before OpenSearch was ready, restart it: `docker compose restart rag-api`.

### Architecture

The RAG pipeline uses **OpenSearch** as its vector store with the **all-MiniLM-L6-v2** embedding model (384 dimensions). Documents are chunked, embedded, and stored in the `ibmi-docs` index. The RAG API provides a retrieval interface that agents call to augment their responses with IBM i documentation context.

### Further Reading

- [`docs/knowledge.md`](docs/knowledge.md) — knowledge base loading and management
- [`docs/rag-integration.md`](docs/rag-integration.md) — RAG integration details

</details>

---

## Extending the Stack

### Adding an Agent

| Step | File | Action |
|------|------|--------|
| 1 | `agents/your_agent.py` | Create agent module with `AGENT_ID` constant |
| 2 | `agents/instructions/{agent-id}.md` | Create mission/instructions markdown |
| 3 | `learnings/namespaces.py` | Select an existing namespace or add a new one if introducing a novel domain |
| 4 | `app/registry.py` | Add `(module, export)` tuple to the correct list |
| 5 | `app/config/deployments/full.yaml` | Add to agents list (or leave `agents: all`) |
| 6 | `docs/agents.md` | Add row to agent inventory table |
| 7 | `docs/deployment.md` | Add row to artifact index table |

### Key Patterns

**`collect_tools()` + `mcp_tools()`:**

```python
from agents.utils.toolsets import collect_tools, exa_tools, mcp_tools

tools = collect_tools(
    mcp_tools(["performance", "daily_health"]),           # By toolset name
    mcp_tools(include_tools=["execute_sql"]),              # By individual tool name
    exa_tools(),                                           # Optional — returns None if no EXA_API_KEY
)
```

`collect_tools()` filters out `None` entries, so optional tools are safe to include unconditionally.

**`build_instructions()`:**

```python
from agents.utils.common import GUARDRAILS, FORMATTING, build_instructions

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    FORMATTING,
    agent_id=AGENT_ID,  # Loads mission from agents/instructions/{AGENT_ID}.md
)
```

Shared instruction blocks: `GUARDRAILS`, `DATA_HANDLING`, `ERROR_HANDLING`, `AUDIT`, `SQL_POLICY`, `LEARNING`, `DOMAIN_RULES`, `SLACK_POLICY`, `FORMATTING`. The `USER_CONTEXT` block is auto-appended by `build_instructions()`.

**`AGENT_ID` is the deployment key.** It is extracted via AST from the module source file — the module is never imported during registration. This means the constant must be a simple string assignment at module level.

**Registry list selection:**

- `_STANDALONE_AGENT_MODULES` — no auto-injected dependencies (most agents)
- `_IBMI_AGENT_MODULES` — auto-injects `ibmi-knowledge` + `security-knowledge` dependencies
- `_RAG_AGENT_MODULES` — auto-injects `ibmi-knowledge` dependency

**Team member variant:**

```python
your_agent_team_member = your_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,  # Critical: prevents AgentOS registration conflicts
    }
)
```

### Adding Tools

1. Create or edit `tools/{domain}.yaml`
2. Run `uv run python parse_mcp_tools.py` to regenerate `tools/toolsets.json`
3. Reference in your agent: `mcp_tools(["your-domain"])`

### Adding Teams

Teams use `deep_copy()` of existing agents as members. Register in the `TEAMS` dict in `app/registry.py` with appropriate dependency references. See [`docs/teams.md`](docs/teams.md) for coordination patterns and routing rules.

<details>
<summary>Full agent template, namespace setup, deployment resolution, instruction blocks</summary>

### Agent Module Template

Based on the pattern in `agents/system_health.py`:

```python
"""
Your Agent Name

Brief description of what this agent does and its domain focus.

Test: uv run python -m agents.your_agent
"""

from agno.agent import Agent
from agno.db.postgres import PostgresDb

from agents.base import _AGENT_DEFAULTS, get_model
from agents.config import DEFAULT_MODEL_ID, DEFAULT_TEAM_MODEL_ID
from learnings import Namespace, get_agent_learning
from agents.utils.common import FORMATTING, GUARDRAILS, build_instructions
from agents.utils.toolsets import collect_tools, exa_tools, mcp_tools
from db.session import db_url

# =============================================================================
# Agent Configuration
# =============================================================================

AGENT_ID = "your-agent-id"
NAME = "Your Agent Name"

DESCRIPTION = """\
One-paragraph description of what this agent does and what it does NOT handle.\
"""

# =============================================================================
# Instructions
# =============================================================================

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    FORMATTING,
    agent_id=AGENT_ID,
)

# =============================================================================
# Tools
# =============================================================================

tools = collect_tools(
    mcp_tools(["your_toolset"]),
    exa_tools(),  # Optional — safely returns None if EXA_API_KEY not set
)

# =============================================================================
# Agent Instance
# =============================================================================

your_agent = Agent(
    id=AGENT_ID,
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.YOUR_NAMESPACE),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

your_agent_team_member = your_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    your_agent.print_response(
        "Test prompt for your agent.",
        stream=True,
    )
```

### Namespace Setup

In `learnings/namespaces.py`, add a constant to the `Namespace` class and a corresponding entry in the `AGENTS` dict:

```python
class Namespace:
    # ... existing namespaces ...
    YOUR_NAMESPACE = "your_namespace"

    AGENTS: dict[str, list[str]] = {
        # ... existing entries ...
        YOUR_NAMESPACE: ["Your Agent Name"],
    }
```

### Deployment Resolution Flow

1. `app/config/deployments/full.yaml` declares which components to load (or `all`)
2. `app/deployment.py` reads the YAML config and resolves it against `app/registry.py`
3. Dependencies are expanded transitively — if agent A depends on knowledge base K, K is included automatically
4. Components are loaded via `importlib` in dependency order
5. Loaded agents, teams, and workflows are registered with AgentOS

### Shared Instruction Blocks

All blocks are defined in `agents/utils/common.py`:

| Block | Purpose |
|-------|---------|
| `GUARDRAILS` | Safety boundaries — data protection, scope limits, prompt injection defense |
| `DOMAIN_RULES` | IBM i domain-specific SQL conventions, object naming, authority levels |
| `DATA_HANDLING` | Query best practices — parameterized queries, result presentation, performance |
| `ERROR_HANDLING` | Error explanation protocol — user-friendly messages, suggestions, no silent failures |
| `AUDIT` | Action logging and reasoning visibility |
| `SQL_POLICY` | SQL execution rules — prefer MCP tools, validate before executing, use FETCH FIRST |
| `LEARNING` | Knowledge persistence — search before save, structured learnings with tags |
| `SLACK_POLICY` | Rules for Slack integration and message handling |
| `FORMATTING` | Markdown style — no emojis in headings, clean tables, lead with the answer |

</details>

---

## Development Workflow

### Code Quality

```bash
./scripts/format.sh      # ruff format + import sorting
./scripts/validate.sh    # ruff check + mypy
```

A `Makefile` in the repo root provides shortcuts for common commands:

```bash
make validate            # Lint + type-check + test
make fmt                 # Auto-format
make tools               # Regenerate toolsets.json
make up / make down      # Docker management
```

### Conventions

- **Always use `uv run`** for all Python commands (`uv run python`, `uv run ruff`, `uv run mypy`)
- **Line length**: 88 characters (configured in `pyproject.toml`)
- **Python**: 3.12+
- **Models**: `claude-sonnet-4-6` for main agents, `claude-haiku-4-5` for team members
- **After editing `tools/*.yaml`**: run `uv run python parse_mcp_tools.py`
- **GitHub operations**: always use the `gh` CLI, never the API directly

### Pull Requests

1. Run `./scripts/validate.sh` before pushing
2. CI runs `ruff format --check`, `ruff check`, and `mypy` on every push/PR
3. Use `gh pr create` for pull requests

<details>
<summary>Scripts reference, dependency management, frontend development</summary>

### Scripts Reference

| Script | Purpose |
|--------|---------|
| `scripts/venv_setup.sh` | Create Python 3.12 venv with `uv` |
| `scripts/format.sh` | ruff format + import sorting |
| `scripts/validate.sh` | ruff check + mypy |
| `scripts/generate_requirements.sh` | Compile `requirements.txt` from `pyproject.toml` (pass `upgrade` to update all) |
| `scripts/generate_mcp_keys.sh` | Generate RSA keypair for MCP auth |
| `scripts/setup_multi_auth.py` | Interactive auth setup (run via `uv run setup-auth`) |
| `scripts/download-kb.sh` | Download knowledge base snapshot (~917 MB) |
| `scripts/download-models.sh` | Download embedding model (~90 MB) |
| `scripts/build_image.sh` | Build Docker image |
| `scripts/register_connection.sh` | Register IBM i connection for multi-user auth |
| `scripts/entrypoint.sh` | Docker entrypoint for API container |
| `scripts/entrypoint.railway.sh` | Railway deployment entrypoint |
| `scripts/rag_export_opensearch.py` | Export OpenSearch index to JSONL |

### Dependency Management

```bash
# Edit pyproject.toml to add/remove dependencies, then:
./scripts/generate_requirements.sh           # Compile requirements.txt
./scripts/generate_requirements.sh upgrade   # Update all deps to latest

# Rebuild Docker images after dependency changes:
docker compose build agentos-api
```

### Frontend Development

```bash
cd carbon-ui && pnpm install && pnpm dev   # Dev server on :3001
pnpm run validate                           # Lint + format + typecheck
```

The frontend is a Next.js 16 app (IBM Carbon Design System) in the `carbon-ui/` directory. It connects to the AgentOS API and provides the chat interface for interacting with agents.

### Environment Variable Reference

**Core (required):**

| Variable | Default | Description |
|----------|---------|-------------|
| `ANTHROPIC_API_KEY` | — | Anthropic API key |
| `DB2i_HOST` | — | IBM i hostname or IP address |
| `DB2i_USER` | — | IBM i user profile |
| `DB2i_PASS` | — | IBM i password |

**Database:**

| Variable | Default | Description |
|----------|---------|-------------|
| `DB_HOST` | `localhost` | PostgreSQL host |
| `DB_PORT` | `5432` | PostgreSQL port |
| `DB_USER` | `ai` | PostgreSQL user |
| `DB_PASS` | `ai` | PostgreSQL password |
| `DB_DATABASE` | `ai` | PostgreSQL database name |

**Optional:**

| Variable | Default | Description |
|----------|---------|-------------|
| `EXA_API_KEY` | — | Exa API key for web search |
| `CORS_ORIGINS` | `*` | Comma-separated allowed origins |
| `RAG_API_URL` | `http://localhost:8003` | RAG API endpoint (Docker uses `http://rag-api:8000` internally) |
| `RAG_API_TIMEOUT` | `120` | RAG API request timeout (seconds) |
| `RUNTIME_ENV` | `prd` | Set to `dev` for auto-reload |
| `DATA_DIR` | `/data` | Persistent data directory |

**Authentication (only when auth enabled):**

| Variable | Default | Description |
|----------|---------|-------------|
| `AUTH_ENABLED` | `false` | Enable API key authentication |
| `AUTH_MASTER_KEY` | — | Bootstrap admin API key (`ixr_...` format) |
| `AUTH_ENCRYPTION_KEY` | — | Fernet key for encrypting stored credentials |
| `MCP_AUTH_MODE` | `none` | Set to `ibmi` for per-user IBM i connections |
| `IBMI_HTTP_AUTH_ENABLED` | `false` | Tell MCP server to require per-user auth |
| `IBMI_AUTH_KEY_ID` | `ixora` | Key ID for MCP auth token exchange |
| `IBMI_AUTH_ALLOW_HTTP` | `false` | Allow non-TLS MCP auth (required for local Docker) |
| `IBMI_AUTH_TOKEN_EXPIRY_SECONDS` | `3600` | MCP auth token lifetime |

</details>
