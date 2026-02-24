# Contributing to Ixora

Local development setup guide. This is the single source of truth for getting the project running on your machine.

## Prerequisites

| Tool | Version | Install |
|------|---------|---------|
| Python | 3.12+ | [python.org](https://www.python.org/downloads/) |
| uv | latest | [docs.astral.sh/uv](https://docs.astral.sh/uv/) |
| Docker + Compose | latest | [docker.com](https://docs.docker.com/get-docker/) |
| Node.js | 20+ | [nodejs.org](https://nodejs.org/) |
| pnpm | latest | `npm install -g pnpm` |

You also need:
- An **Anthropic API key** (`ANTHROPIC_API_KEY`)
- Access to an **IBM i system** (hostname, user, password) for the MCP server

## 1. Clone and configure environment

```bash
git clone <repo-url> && cd ixora
cp example.env .env
```

Edit `.env` with your credentials:

```bash
# Required
ANTHROPIC_API_KEY=sk-ant-...

# Required — IBM i connection (used by the MCP server)
DB2i_HOST=your-ibm-i-hostname
DB2i_USER=your-user
DB2i_PASS=your-password
```

Everything else has working defaults. Optional additions:

| Variable | Purpose |
|----------|---------|
| `OPENAI_API_KEY` | Embeddings (used by some agents) |
| `EXA_API_KEY` | Web research tools (Pal agent) |
| `SLACK_TOKEN` | Slack integration for agents |

Database credentials default to `ai`/`ai`/`ai` and match the Docker Compose Postgres service out of the box.

## 2. Python environment

```bash
./scripts/venv_setup.sh
source .venv/bin/activate
```

This creates a `.venv` with Python 3.12, installs all dependencies from `requirements.txt`, and installs the project in editable mode with dev tools (ruff, mypy, pytest).

**Convention:** Always run Python commands via `uv run` (e.g., `uv run python`, `uv run ruff`, `uv run mypy`). Never invoke them directly.

## 3. Start services

### Option A: Full stack in Docker (recommended first run)

```bash
docker compose up -d --build
```

This starts all four services:

| Service | Port | What it does |
|---------|------|-------------|
| `agentos-db` | 5432 | PostgreSQL + pgvector (sessions, memory, knowledge) |
| `ibmi-mcp-server` | 3010 | IBM i MCP tool server (connects to your IBM i) |
| `agentos-api` | 8000 | FastAPI backend (agents, teams, workflows) |
| `agent-ui` | 3000 | Next.js chat frontend |

Open http://localhost:3000, set the endpoint to `http://localhost:8000`, and start chatting.

### Option B: API locally + dependencies in Docker (faster iteration)

Start only the database and MCP server in Docker:

```bash
docker compose up -d agentos-db ibmi-mcp-server
```

Run the API with hot reload on your host:

```bash
uv run python -m app.main
```

The API starts on http://localhost:8000. The CLI automatically sets `MCP_URL=http://localhost:3010/mcp` for local dev.

### Option C: Frontend locally

If you're working on the frontend:

```bash
cd agent-ui
pnpm install
pnpm dev
```

Dev server on http://localhost:3000. Change the endpoint URL in the sidebar to `http://localhost:8000`.

## 4. Auth (disabled locally)

`compose.override.yaml` sets `AUTH_ENABLED=false` for local Docker development. No API keys or tokens needed. Create the file if it doesn't exist:

```yaml
# compose.override.yaml
services:
  agentos-api:
    environment:
      AUTH_ENABLED: "false"

  agentos-api-multi:
    environment:
      AUTH_ENABLED: "false"
```

If you need to test auth locally:

```bash
# Generate a key
uv run python -c "from auth.service import AuthService; print(AuthService.generate_key())"

# Set in .env
AUTH_ENABLED=true
AUTH_MASTER_KEY=ixr_<the-key-you-generated>

# Restart the API — the master key is registered on first boot
```

Manage keys with the CLI:

```bash
export AUTH_MASTER_KEY=ixr_...
uv run apikeys list
uv run apikeys create --name "dev-key"
uv run apikeys revoke <key-id>
```

## 5. Using the CLI

The CLI lets you interact with agents directly without the frontend:

```bash
# List all available agents, teams, and workflows
uv run python cli.py --list

# Interactive REPL with an agent
uv run python cli.py --agent text2sql

# One-shot prompt
uv run python cli.py --agent text2sql --prompt "What tables are in QIWS?"

# Run a workflow
uv run python cli.py --agent wf-performance

# Run the triage team (routes to sub-teams automatically)
uv run python cli.py --agent ibmi-team
```

REPL commands: `/help`, `/agents`, `/use <agent-key>`, `/quit`

## 6. Code quality

Run before every commit:

```bash
./scripts/format.sh      # ruff format + import sorting
./scripts/validate.sh    # ruff check + mypy type checking
```

Or individually:

```bash
uv run ruff format .
uv run ruff check .
uv run mypy . --config-file pyproject.toml
```

Frontend:

```bash
cd agent-ui && pnpm validate    # lint + format check + typecheck
```

CI (GitHub Actions) runs `ruff format --check`, `ruff check`, and `mypy` on every push and PR.

**Style rules:**
- Line length: 120 characters
- No commented-out code
- Match existing patterns in the file you're editing

## 7. Dependency management

Python dependencies are declared in `pyproject.toml` and compiled to a pinned `requirements.txt`:

```bash
# After editing pyproject.toml:
./scripts/generate_requirements.sh

# To upgrade all deps to latest compatible versions:
./scripts/generate_requirements.sh upgrade
```

Never edit `requirements.txt` directly.

## 8. MCP tool changes

Agent tools are defined as YAML in `tools/*.yaml` and compiled to `tools/toolsets.json`. After editing any YAML tool file:

```bash
uv run python parse_mcp_tools.py
```

This regenerates `toolsets.json`, which agents use to select their tool sets.

## Project structure

```
ixora/
├── agents/              # 28 specialized agents (one file each)
│   ├── base.py          # Shared defaults, model config, tool helpers
│   ├── utils/           # Common instructions, toolset loader
│   └── learn/           # Shared knowledge base, learning machines
├── teams/               # 5 teams (master triage + 4 sub-teams)
├── workflows/           # 3 multi-step workflows
├── tools/               # MCP tool definitions (YAML) + compiled toolsets.json
├── app/
│   ├── main.py          # FastAPI/AgentOS entry point
│   ├── multi_main.py    # Multi-instance variant (port 8100)
│   ├── deployment.yaml  # Which agents/teams/workflows to deploy
│   └── factory.py       # App creation, middleware wiring
├── auth/                # API key auth (service, middleware, router, CLI)
├── db/                  # Database URL builder, session factory
├── learnings/           # CLI tool for inspecting agent learnings
├── agent-ui/            # Next.js 15 frontend
├── scripts/             # Dev scripts (setup, format, validate, etc.)
├── cli.py               # Interactive CLI agent runner
├── parse_mcp_tools.py   # YAML-to-JSON tool compiler
├── compose.yaml         # Docker Compose (all services)
├── compose.override.yaml # Local overrides (auth disabled) — git-ignored
├── example.env          # Template for .env
└── docs/                # Architecture, agents, teams, workflows docs
```

## Common issues

| Problem | Fix |
|---------|-----|
| `uv not found` | Install uv: `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
| MCP server unhealthy | Check IBM i credentials in `.env` (`DB2i_HOST`, `DB2i_USER`, `DB2i_PASS`) |
| `agentos-api` can't reach DB | Ensure `agentos-db` is running: `docker compose up -d agentos-db` |
| Agent UI shows no agents | Set endpoint to `http://localhost:8000` in the sidebar (default is `7777`) |
| `AUTH_ENABLED` errors locally | Verify `compose.override.yaml` exists — it disables auth for local dev |
| Port already in use | Stop conflicting process or change port in `compose.yaml` |
| Python version mismatch | Project requires 3.12+. Check with `python --version` |

## Further reading

Detailed architecture and design docs live in [`docs/`](docs/):

| Doc | Covers |
|-----|--------|
| [`architecture.md`](docs/architecture.md) | System design, services, model config, tool pipeline |
| [`agents.md`](docs/agents.md) | Agent pattern, two-variant design, full inventory |
| [`teams.md`](docs/teams.md) | Triage router, 4 sub-teams, coordination model |
| [`workflows.md`](docs/workflows.md) | Performance, security, and health check workflows |
| [`learning.md`](docs/learning.md) | Two-tier learning system |
| [`auth/README.md`](auth/README.md) | Auth module details, API endpoints, scopes |
