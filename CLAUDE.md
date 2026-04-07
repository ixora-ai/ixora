# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Ixora is a multi-agent AI platform for IBM i systems built on **Agno AgentOS**. Nine specialized agents handle security auditing, database queries, system health, work management, and more — coordinated by teams and backed by a learning system that accumulates IBM i knowledge over time.

Stack: Python 3.12+ (FastAPI/AgentOS) · Next.js 16 frontend (IBM Carbon) · PostgreSQL + pgvector · IBM i MCP server · Docker Compose.

## Commands

```bash
# --- Docker (primary workflow) ---
docker compose up -d                                        # Core stack (no auth)
docker compose -f compose.yaml -f compose.auth.yaml up -d   # With auth
docker compose --profile rag up -d                          # With knowledge base
docker compose down                                         # Stop all

# --- Local development ---
uv run python -m app.main                    # API server
uv run python cli.py --agent text2sql        # Interactive agent REPL
uv run python cli.py --list                  # List all agents/teams/workflows

# --- Code quality (CI runs these on every push/PR) ---
./scripts/format.sh                          # ruff format + import sorting
./scripts/validate.sh                        # ruff check + mypy
uv run ruff check .                          # Lint only
uv run mypy . --config-file pyproject.toml   # Type check only

# --- After editing tools/*.yaml ---
uv run python parse_mcp_tools.py             # Regenerate tools/toolsets.json

# --- Dependencies ---
# Edit pyproject.toml, then:
./scripts/generate_requirements.sh           # Compile requirements.txt

# --- Frontend ---
cd carbon-ui && pnpm install && pnpm dev     # Dev server on :3001

# --- Auth CLIs ---
uv run setup-auth                            # Generate RSA keys + master API key
uv run apikeys create --name "dev"           # Create dev API key
uv run connections list                      # Manage IBM i connections
```

## Architecture

### Request Flow

```
carbon-ui (:3000) → agentos-api (:8000) → ibmi-mcp-server (:3010) → IBM i
                          ↕                         ↕
                     agentos-db (:5432)     tools/*.yaml (compiled to toolsets.json)
```

### Component Model

There are four component kinds: **agents**, **teams**, **workflows**, **knowledge**. All are declared in the **component registry** (`app/registry.py`) — the single source of truth for what exists, module paths, export names, and dependency relationships.

At startup, `app/factory.py` reads `app/config/deployments/full.yaml`, resolves dependencies transitively via `app/deployment.py`, and loads components with `importlib`. If you deploy a team, all its member agents and their knowledge bases are loaded automatically.

**Agent IDs are extracted via AST** — the registry reads each module's `AGENT_ID` string constant without importing it. This means `AGENT_ID` must be a simple string assignment at module level.

### Agent Pattern

Every agent follows a two-variant pattern (see `agents/system_health.py` as reference):

1. **Main agent** — Full-featured, registered in AgentOS, has an `AGENT_ID`
2. **Team member** — Created via `Agent.deep_copy()` by the team, model swapped to Haiku, `id=None`

Key building blocks:
- `AGENT_ID` — deployment key, must be a simple string at module level
- `build_instructions(GUARDRAILS, FORMATTING, ..., agent_id=AGENT_ID)` — composes shared blocks from `agents/utils/common.py` with the mission from `agents/instructions/{AGENT_ID}.md`
- `mcp_tools(["performance", "daily_health"])` — resolves toolset names from `tools/toolsets.json` into MCP tool connections
- `collect_tools(mcp_tools(...), exa_tools())` — aggregates tools, filters `None` (so optional tools like Exa are safe)
- `get_agent_learning(Namespace.HEALTH)` — domain-namespaced learning from shared PgVector knowledge base

### Model Configuration

Three-tier priority: `agent_models.yaml` per-agent overrides → env vars (`IXORA_AGENT_MODEL`, `IXORA_TEAM_MODEL`) → hardcoded defaults (`claude-sonnet-4-6`, `claude-haiku-4-5`). Resolved by `get_model()` in `agents/base.py`.

### Tool Pipeline

`tools/*.yaml` → `parse_mcp_tools.py` → `tools/toolsets.json` → `mcp_tools()` factory → MCPTools connecting to `ibmi-mcp-server:3010`. **Always run `uv run python parse_mcp_tools.py` after editing any YAML tool definition.**

### Registry Lists

When adding an agent, place it in the correct tuple in `app/registry.py`:
- `_STANDALONE_AGENT_MODULES` — no auto-injected dependencies (most agents)
- `_IBMI_AGENT_MODULES` — auto-injects `ibmi-knowledge` + `security-knowledge`
- `_RAG_AGENT_MODULES` — auto-injects `ibmi-knowledge`

### Auth System

Off by default. Two independent layers controlled by `compose.auth.yaml`:
- **API Key Auth** (`AUTH_ENABLED=true`) — `Authorization: Bearer ixr_<token>`
- **Multi-User IBM i Auth** (`MCP_AUTH_MODE=ibmi`) — per-user encrypted connections, RSA+AES token exchange with MCP server

Key modules: `auth/middleware.py` (orchestration), `auth/mcp_tokens.py` (RSA flow), `auth/connections.py` (CRUD), `agents/utils/lazy_mcp.py` (deferred MCP connect for per-request auth).

## Documentation

Detailed docs in [`docs/`](docs/):

| Document | Focus |
|----------|-------|
| [`docs/docker-guide.md`](docs/docker-guide.md) | End-to-end Docker/Podman setup, profiles, troubleshooting |
| [`docs/architecture.md`](docs/architecture.md) | Services, model config, tool pipeline, storage |
| [`docs/agents.md`](docs/agents.md) | Agent pattern, shared blocks, inventory |
| [`docs/teams.md`](docs/teams.md) | Team coordination, routing rules, deep_copy |
| [`docs/learning.md`](docs/learning.md) | Two-tier learning: shared knowledge + agent machines |
| [`docs/knowledge.md`](docs/knowledge.md) | Curated knowledge bases, loading, adding domains |
| [`docs/deployment.md`](docs/deployment.md) | Registry, dependency resolution, YAML config |
| [`auth/README.md`](auth/README.md) | API keys, multi-user auth, connection management |

The `_archive/` directory contains experimental agents not in the main inventory.

## Conventions

- **Always use `uv run`** for all Python commands — never invoke `python`, `ruff`, `mypy` directly
- **Line length**: 88 characters (ruff + mypy in `pyproject.toml`)
- **GitHub**: Use the `gh` CLI for all GitHub operations — never the API directly
- **MCP URL**: `http://ibmi-mcp-server:3010/mcp` in Docker; `cli.py` auto-overrides to `http://localhost:3010/mcp`

## `.project/` — AI Workspace

Gitignored scratch space for drafts, reports, reference materials, and project notes that don't belong in the repo. Use it for any generated artifact that supports the project but isn't source code.
