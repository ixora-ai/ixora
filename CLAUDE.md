# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Ixora is a multi-agent AI solution for IBM i systems built on the **Agno AgentOS** framework. It provides specialized agents for Db2/i database queries, system performance monitoring, security auditing, PTF management, and personal knowledge management. The stack is: FastAPI backend (AgentOS) + Next.js 15 frontend + PostgreSQL (pgvector) + IBM i MCP server, fully containerized with Docker Compose.

## Commands

### Development Setup
```bash
./scripts/venv_setup.sh        # Create Python 3.12 venv with uv
source .venv/bin/activate
cp example.env .env            # Configure required env vars
docker compose up -d agentos-db ibmi-mcp-server  # Start dependencies
```

### Running
```bash
# Full stack (Docker)
docker compose up -d --build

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

### Frontend (agent-ui/)
```bash
cd agent-ui && pnpm install && pnpm dev   # Dev server on :3000
pnpm run validate                          # Lint + format + typecheck
```

## Architecture

For detailed architecture documentation, see the [`docs/`](docs/) folder:

| Document | Description |
|----------|-------------|
| [`docs/architecture.md`](docs/architecture.md) | System architecture, services, model config, tool pipeline, storage |
| [`docs/agents.md`](docs/agents.md) | Agent pattern, two-variant design, base utilities, full agent inventory |
| [`docs/teams.md`](docs/teams.md) | Triage router, 4 sub-teams, coordination model, deep_copy pattern |
| [`docs/workflows.md`](docs/workflows.md) | 3 multi-step workflows: performance, security, health check |
| [`docs/learning.md`](docs/learning.md) | Two-tier learning system: shared knowledge base and agent learning machines |
| [`auth/README.md`](auth/README.md) | Authentication: API keys, multi-user IBM i auth, connection management |
| [`docs/changelog.md`](docs/changelog.md) | What changed on the `feat/more-agents-and-workflows` branch |

### Quick Summary

- **16 agents** in `agents/` — each exports a main agent (Sonnet, full storage) and a team member (Haiku via `deep_copy`)
- **4 sub-teams** in `teams/` — Security, Operations, Database, Navigation — coordinated by a master triage team
- **3 workflows** in `workflows/` — Performance Investigation, Security Compliance, System Health Check
- **MCP tools** defined in `tools/*.yaml`, compiled to `tools/toolsets.json`, served by `ibmi-mcp-server:3010`
- **Entry points**: `app/main.py` (AgentOS API), `cli.py` (interactive CLI)
- **Storage**: PostgreSQL + pgvector for sessions/memory/knowledge, DuckDB for Pal agent

### Docker Compose Services

| Service | Port | Purpose |
|---------|------|---------|
| `agentos-db` | 5432 | PostgreSQL with pgvector |
| `agentos-api` | 8000 | FastAPI/AgentOS backend |
| `ibmi-mcp-server` | 3010 | IBM i MCP tool server (Node.js) |
| `agent-ui` | 3000 | Next.js frontend |

## Authentication

Auth is **off by default**. For local agent development, no auth configuration is needed.

| Variable | Default | Effect |
|----------|---------|--------|
| `AUTH_ENABLED` | `false` | When `false`, all API requests pass through without authentication |
| `MCP_AUTH_MODE` | `none` | When `none`, agents use shared MCP credentials from `.env` (single-user) |

To enable multi-user auth: `AUTH_ENABLED=true` + `MCP_AUTH_MODE=ibmi`, or run `uv run setup-auth`.

### Auth CLIs
```bash
uv run apikeys list                  # Manage API keys
uv run connections list              # Manage IBM i connections
uv run connections create --name "Production" --host ibmi.example.com --user MYUSER --default
uv run setup-auth                    # One-command full auth setup
```

Full documentation: [`auth/README.md`](auth/README.md)

## Key Conventions

- **Always use `uv run`**: All Python commands must be run via `uv run` (e.g., `uv run python`, `uv run ruff`, `uv run mypy`). Never invoke `python`, `ruff`, `mypy`, or other Python tools directly.
- **Line length**: 120 characters (ruff + mypy config in `pyproject.toml`)
- **Python**: 3.12+, managed with `uv`
- **Models**: Main agents use `claude-sonnet-4-5`, team members use `claude-haiku-4-5`
- **MCP URL**: Defaults to `http://ibmi-mcp-server:3010/mcp` in Docker; `cli.py` overrides to `http://localhost:3010/mcp` for local dev
- **Agent instructions**: Compose shared blocks from `agents/utils/common.py` via f-string interpolation (e.g., `{GUARDRAILS}`)
- **CI**: GitHub Actions runs `ruff format --check`, `ruff check`, and `mypy` on every push/PR
- **GitHub**: Use the `gh` CLI for all GitHub operations (issues, PRs, checks, releases). Never use the GitHub API directly or construct URLs manually.
