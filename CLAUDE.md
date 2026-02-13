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
python -m app.main

# CLI agent runner
python cli.py --agent text2sql --prompt "What tables are in QIWS?"
python cli.py --agent text2sql    # Interactive REPL
python cli.py --list              # List available agents
```

### Code Quality
```bash
./scripts/format.sh            # ruff format + import sorting
./scripts/validate.sh          # ruff check + mypy
ruff format .                  # Format only
ruff check .                   # Lint only
mypy . --config-file pyproject.toml  # Type check only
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
python parse_mcp_tools.py      # Regenerates tools/toolsets.json
```

### Frontend (agent-ui/)
```bash
cd agent-ui && pnpm install && pnpm dev   # Dev server on :3000
pnpm run validate                          # Lint + format + typecheck
```

## Architecture

### Agent Pattern

Every agent follows a two-variant pattern defined in `agents/<name>_agent.py`:

1. **Main agent** — Full-featured (Claude Sonnet, PostgreSQL storage, session history, agentic memory, retries). Registered in `app/main.py` and served via AgentOS API.
2. **Team member variant** — Lightweight (Claude Haiku, no storage). Used by the team leader in `teams/ibmi_team.py` for coordinated multi-agent responses.

```
agents/
├── text2sql_agent.py           # Each file exports: agent + team_member
├── performance_agent.py
├── security_audit_agent.py
├── ...
└── utils/
    ├── common.py               # Shared instruction blocks (GUARDRAILS, DATA_HANDLING, etc.)
    └── tools.py                # get_toolset() / get_toolsets() — loads from tools/toolsets.json
```

### Tool System (MCP)

Tools are defined as YAML in `tools/*.yaml`, parsed into `tools/toolsets.json` by `parse_mcp_tools.py`. Agents reference tools by toolset name:

```python
from agents.utils.tools import get_toolset
MCPTools(url=MCP_URL, include_tools=get_toolset("text2sql"))
```

The IBM i MCP server (`@ibm/ibmi-mcp-server`) runs as a Docker service on port 3010, reads YAML from the mounted `tools/` directory, and connects to the IBM i system via `DB2i_*` env vars.

### Team Coordination

`teams/ibmi_team.py` defines a `Team` with a Sonnet leader that routes requests to Haiku team members. The leader synthesizes responses across specialists (performance, security, PTF, text2sql, sample data).

### Application Entry Point

`app/main.py` creates an `AgentOS` instance that registers all agents, teams, and knowledge bases, then exposes them as a FastAPI app with tracing and MCP server enabled. The `config.yaml` alongside it defines UI quick-prompt suggestions.

### Storage

- **PostgreSQL + pgvector** — Agent sessions, memories, knowledge embeddings. Connection built from `DB_*` env vars in `db/url.py`, factory in `db/session.py`.
- **DuckDB** — Local structured storage for the Pal agent (`/data/pal.db`).
- Each agent/knowledge base uses isolated table names to share the same PostgreSQL instance.

### Docker Compose Services

| Service | Port | Purpose |
|---------|------|---------|
| `agentos-db` | 5432 | PostgreSQL with pgvector |
| `agentos-api` | 8000 | FastAPI/AgentOS backend |
| `ibmi-mcp-server` | 3010 | IBM i MCP tool server (Node.js) |
| `agent-ui` | 3000 | Next.js frontend |

## Key Conventions

- **Line length**: 120 characters (ruff + mypy config in `pyproject.toml`)
- **Python**: 3.12+, managed with `uv`
- **Models**: Main agents use `claude-sonnet-4-5`, team members use `claude-haiku-4-5`
- **MCP URL**: Defaults to `http://ibmi-mcp-server:3010/mcp` in Docker; `cli.py` overrides to `http://localhost:3010/mcp` for local dev
- **Agent instructions**: Compose shared blocks from `agents/utils/common.py` via f-string interpolation (e.g., `{GUARDRAILS}`)
- **CI**: GitHub Actions runs `ruff format --check`, `ruff check`, and `mypy` on every push/PR
