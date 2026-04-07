# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Ixora is a multi-agent AI solution for IBM i systems built on the **Agno AgentOS** framework. It provides specialized agents for Db2/i database queries, system performance monitoring, security auditing, PTF management, and personal knowledge management. The stack is: FastAPI backend (AgentOS) + Next.js 16 frontend (IBM Carbon Design) + PostgreSQL (pgvector) + IBM i MCP server, fully containerized with Docker Compose.

## Commands

### Development Setup
```bash
./scripts/venv_setup.sh        # Create Python 3.12 venv with uv
source .venv/bin/activate
cp example.env .env            # Configure required env vars
docker compose up -d agentos-db ibmi-mcp-server  # Start dependencies
```

### Running (Docker)
```bash
# Quick agent testing — no auth
docker compose up -d

# With auth (API keys + per-user MCP connections)
docker compose -f compose.yaml -f compose.auth.yaml up -d

# With auth + system-ui (admin dashboard)
docker compose -f compose.yaml -f compose.auth.yaml --profile auth up -d

# With knowledge base (RAG)
docker compose --profile rag up -d

# Multi-instance API server (port 8100)
docker compose --profile multi up -d

# Stop all
docker compose down
```

### Running (Local)
```bash
# API only (local dev)
uv run python -m app.main

# CLI agent runner
uv run python cli.py --agent text2sql --prompt "What tables are in QIWS?"
uv run python cli.py --agent text2sql    # Interactive REPL
uv run python cli.py --list              # List available agents
```

### Code Quality
```bash
./scripts/format.sh            # ruff format + import sorting
./scripts/validate.sh          # ruff check + mypy
uv run ruff format .                  # Format only
uv run ruff check .                   # Lint only
uv run mypy . --config-file pyproject.toml  # Type check only
```

### Dependency Management
```bash
# Edit pyproject.toml, then:
./scripts/generate_requirements.sh           # Compile requirements.txt
./scripts/generate_requirements.sh upgrade   # Update all deps
```

### Tool Changes
```bash
# After editing any tools/*.yaml file:
uv run python parse_mcp_tools.py      # Regenerates tools/toolsets.json
```

### Frontend (carbon-ui/)
```bash
cd carbon-ui && pnpm install && pnpm dev   # Dev server on :3001
pnpm run validate                           # Lint + format + typecheck
```

## Architecture

For detailed architecture documentation, see the [`docs/`](docs/) folder:

| Document | Description |
|----------|-------------|
| [`docs/docker-guide.md`](docs/docker-guide.md) | End-to-end local development with Docker/Podman |
| [`docs/architecture.md`](docs/architecture.md) | System architecture, services, model config, tool pipeline, storage |
| [`docs/agents.md`](docs/agents.md) | Agent pattern, instructions, base utilities, agent inventory |
| [`docs/teams.md`](docs/teams.md) | Team coordination, deep_copy pattern, routing rules |
| [`docs/workflows.md`](docs/workflows.md) | Multi-step workflow pipelines |
| [`docs/learning.md`](docs/learning.md) | Two-tier learning system: shared knowledge base and agent learning machines |
| [`docs/knowledge.md`](docs/knowledge.md) | Curated knowledge bases: loading, Railway deployment, adding new domains |
| [`auth/README.md`](auth/README.md) | Authentication: API keys, multi-user IBM i auth, connection management |

### Archived agents

The `_archive/` directory contains agents that were experimented with but ultimately not included in the main inventory. They may be resurrected in the future or serve as reference for new agent development.

### Quick Summary

- **9 agents** in `agents/` — Security, System Health, DB Explorer, DB Performance, Work Management, System Config, SQL Service Guide, Text-to-SQL, Knowledge — instructions in `agents/instructions/*.md`
- **2 teams** in `teams/` — IBM i Team (coordinator with 9 specialists) + Multi-System Security (dynamic)
- **1 workflow** in `workflows/` — Security Assessment (5-step pipeline)
- **Component registry** in `app/registry.py` — single source of truth for specs and dependencies
- **MCP tools** defined in `tools/*.yaml`, compiled to `tools/toolsets.json`, served by `ibmi-mcp-server:3010`
- **Entry points**: `app/main.py` (AgentOS API), `cli.py` (interactive CLI)
- **Storage**: PostgreSQL + pgvector for sessions/memory/knowledge

### Docker Compose Services

| Service | Port | Profile | Purpose |
|---------|------|---------|---------|
| `agentos-db` | 5432 | — | PostgreSQL with pgvector |
| `ibmi-mcp-server` | 3010 | — | IBM i MCP tool server (Node.js) |
| `agentos-api` | 8000 | — | FastAPI/AgentOS backend |
| `carbon-ui` | 3000 | — | Next.js 16 frontend (IBM Carbon Design) |
| `system-ui` | 3001 | `auth` | Admin dashboard (connections, API keys) |
| `agentos-api-multi` | 8100 | `multi` | Multi-instance API server |
| `agentos-gateway` | 8200 | `gateway` | A2A federation gateway |
| `opensearch` | 9200 | `rag` | OpenSearch for knowledge base |
| `rag-api` | 8003 | `rag` | RAG API for document search |

## Authentication

Auth is controlled by a two-file Docker Compose approach. The base `compose.yaml` defaults to **no auth**. To enable auth, layer `compose.auth.yaml` on top.

| Variable | Default | Effect |
|----------|---------|--------|
| `AUTH_ENABLED` | `false` | When `false`, all API requests pass through without authentication |
| `MCP_AUTH_MODE` | `none` | When `none`, agents use shared MCP credentials from `.env` (single-user) |
| `AUTH_MASTER_KEY` | — | Admin API key (required when auth enabled) |
| `AUTH_ENCRYPTION_KEY` | — | Fernet key for encrypting stored credentials (required when auth enabled) |
| `CORS_ORIGINS` | — | Comma-separated allowed origins (e.g. `http://localhost:3001,https://os.agno.com`) |

### No auth (default)
```bash
docker compose up -d    # Auth disabled in compose.yaml
```
MCP server uses shared credentials from `DB2i_HOST`/`DB2i_USER`/`DB2i_PASS` in `.env`.

### With auth
Set auth keys in `.env` (or run `uv run setup-auth`), then use the auth compose file:
```bash
docker compose -f compose.yaml -f compose.auth.yaml up -d

# With system-ui admin dashboard
docker compose -f compose.yaml -f compose.auth.yaml --profile auth up -d
```

### Auth CLIs
```bash
uv run apikeys list                  # Manage API keys
uv run connections list              # Manage IBM i connections
uv run connections create --name "Production" --host ibmi.example.com --user MYUSER --default
uv run setup-auth                    # One-command full auth setup
```

Full documentation: [`auth/README.md`](auth/README.md)

## `.project/` — AI Workspace

Gitignored scratch space for project-level artifacts that Claude can read and write but that don't belong in the repo. Treat it like `tmp/` — keeps the project clean while giving AI a place to work.

```
.project/
  artifacts/    # Reference materials (presentations, PDFs, images)
  docs/         # Draft documents, use case writeups, proposals
  reports/      # Generated analysis reports (auth reviews, architecture audits)
  memory/       # Project-specific notes and context for future sessions
```

**When to use `.project/`:**
- Writing drafts, reports, or analysis that isn't ready for the repo
- Storing reference materials (slides, PDFs) that inform agent work
- Saving project context that should persist across conversations but not ship in git
- Any generated artifact that supports the project but isn't source code

**Do not use `.project/` for:**
- Code that should be committed — put it in the real source tree
- Claude Code settings — those stay in `.claude/`
- Temporary throwaway output — just print it, don't save it

## Key Conventions

- **Always use `uv run`**: All Python commands must be run via `uv run` (e.g., `uv run python`, `uv run ruff`, `uv run mypy`). Never invoke `python`, `ruff`, `mypy`, or other Python tools directly.
- **Line length**: 88 characters (ruff + mypy config in `pyproject.toml`)
- **Python**: 3.12+, managed with `uv`
- **Models**: Main agents use `claude-sonnet-4-6`, team members use `claude-haiku-4-5`
- **MCP URL**: Defaults to `http://ibmi-mcp-server:3010/mcp` in Docker; `cli.py` overrides to `http://localhost:3010/mcp` for local dev
- **Agent instructions**: Compose shared blocks from `agents/utils/common.py` via f-string interpolation (e.g., `{GUARDRAILS}`)
- **CI**: GitHub Actions runs `ruff format --check`, `ruff check`, and `mypy` on every push/PR
- **GitHub**: Use the `gh` CLI for all GitHub operations (issues, PRs, checks, releases). Never use the GitHub API directly or construct URLs manually.
