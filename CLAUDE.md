# CLAUDE.md

## Project Overview

Ixora is a multi-agent AI platform for IBM i systems built on **Agno AgentOS**. Specialized agents handle security auditing, database queries, system health, work management, and more — coordinated by teams and backed by a learning system.

Stack: Python 3.12+ (FastAPI/AgentOS) · Next.js 16 frontend (IBM Carbon) · PostgreSQL + pgvector · IBM i MCP server · Docker Compose.

## Workflow Rules

1. **Validate before done** — after any Python change, and **always before committing**:
   1. `make lint` — runs `ruff format --check` + `ruff check` + `mypy` (or `make ruff-format` / `make ruff` / `make mypy` individually). **All three matter — CI's `validate` job runs each as a separate step, so a missed format pass is a red CI even when `ruff check` is clean.**
   2. `make test-cov` — runs tier 1 + 3 (no infra), enforces 85% coverage gate on the 6 tier-1 source files
   3. `make test-integration` — runs tier 2 (real Postgres + real MCP). **Run after every code change** that could touch DB, auth, MCP, or factory wiring. Needs `docker compose up -d agentos-db`; tier auto-skips if Postgres is unreachable, so a clean run is required, not just a non-failure.
   4. Do not commit if any of the three are red. CI runs the same gates and will block the merge.
2. **Restart Docker after code changes** — `docker compose restart agentos-api` (uvicorn reload is unreliable for new files, import changes, or startup modules)
3. **Always use `uv run`** for Python commands — never bare `python`, `ruff`, `mypy`
4. **Use `gh` CLI** for all GitHub operations — never MCP GitHub tools or raw API
5. **After editing `tools/*.yaml`** — run `uv run python parse_mcp_tools.py` to regenerate `tools/toolsets.json`
6. **Tests are non-negotiable proof of done** — a green `make lint` is necessary but not sufficient. A change isn't complete until the relevant tier passes:
   - Pure functions / refactors of existing covered code → `make test-unit` must stay green
   - New auth / DB / MCP code → add a tier 2 test in `tests/integration/`
   - New FastAPI route or middleware change → add a tier 3 test in `tests/http/`
   - New module under `app/`, `auth/`, `learning/`, `parse_mcp_tools.py` → add to the coverage gate's `--include` list in the `Makefile` and `.github/workflows/tests.yml`

## Commands

```bash
# Docker (primary workflow)
docker compose up -d                  # Start core stack
docker compose restart agentos-api    # Pick up code changes
docker compose down                   # Stop all

# Code quality (run after every code change & before committing)
make lint                                    # ruff + mypy (CI validate gate)
make ruff                                    # ruff only
make mypy                                    # mypy only
./scripts/format.sh                          # Auto-format

# Tests (see Testing section for tier breakdown)
make test-unit                               # Tier 1 — pure unit tests (no infra, ~2s)
make test-http                               # Tier 3 — FastAPI TestClient (no infra)
make test-integration                        # Tier 2 — real Postgres + real MCP
make test-cov                                # Tier 1 + 3 with 85% coverage gate
make test-cov-html                           # HTML coverage report → htmlcov/
make reset-test-db                           # Drop & recreate agentos_test (escape hatch)

# Tool pipeline
uv run python parse_mcp_tools.py             # Regenerate toolsets.json

# Local dev (without Docker)
uv run python -m app.main                    # API server
uv run python cli.py --agent text2sql        # Agent REPL
```

## Architecture

```
carbon-ui (:3000) → agentos-api (:8000) → ibmi-mcp-server (:3010) → IBM i
                          ↕                         ↕
                     agentos-db (:5432)     tools/*.yaml → toolsets.json
```

### Component Model

Four component kinds: **agents**, **teams**, **workflows**, **knowledge**. All declared in `app/registry.py` — the single source of truth for module paths, export names, and dependencies.

At startup, `app/factory.py` reads `app/config/deployments/full.yaml`, resolves dependencies via `app/deployment.py`, and loads components with `importlib`.

**Agent IDs are extracted via AST** — `AGENT_ID` must be a simple string assignment at module level.

### Agent Pattern

Every agent follows a two-variant pattern (reference: `agents/system_health.py`):

1. **Main agent** — registered in AgentOS, has `AGENT_ID`
2. **Team member** — `Agent.deep_copy()`, model swapped to Haiku, `id=None`

Key building blocks:
- `AGENT_ID` — deployment key, simple string at module level
- `build_instructions(GUARDRAILS, FORMATTING, ..., agent_id=AGENT_ID)` — composes shared blocks with mission from `agents/instructions/{AGENT_ID}.md`
- `mcp_tools(["performance", "daily_health"])` — resolves toolset names into MCP connections
- `web_tools()` — Parallel.ai `query_web` sub-agent (default model = team model)
- `collect_tools(mcp_tools(...), *web_tools())` — aggregates tools, filters `None`
- `get_agent_learning(Namespace.HEALTH)` — domain-namespaced learning

### Tool Pipeline

`tools/*.yaml` → `parse_mcp_tools.py` → `tools/toolsets.json` → `mcp_tools()` → MCPTools → `ibmi-mcp-server:3010`

### Model Configuration

Three-tier priority: `agent_models.yaml` per-agent overrides → env vars (`IXORA_AGENT_MODEL`, `IXORA_TEAM_MODEL`) → hardcoded defaults (`claude-sonnet-4-6`, `claude-haiku-4-5`).

### Registry Lists

When adding an agent to `app/registry.py`:
- `_STANDALONE_AGENT_MODULES` — no auto-injected dependencies (most agents)
- `_IBMI_AGENT_MODULES` — auto-injects `ibmi-knowledge` + `security-knowledge`
- `_RAG_AGENT_MODULES` — auto-injects `ibmi-knowledge`

## Testing

Three-tier suite under `tests/` — runs as the verification gate (Workflow Rule 1).

| Tier | Path | Infra | Speed | Purpose |
|------|------|-------|-------|---------|
| 1 — Unit | `tests/unit/` | none | ~2s | Pure functions: registry, deployment, encryption, rate limit, parse_mcp_tools, learning/_format. **Coverage-gated at 85%.** |
| 2 — Integration | `tests/integration/` | real Postgres (+ optional MCP) | ~2s | Auth services, MCP token RSA exchange, learning storage, factory smoke. Auto-creates `agentos_test` DB; **session-scoped probe `pytest.skip()`s the tier when Postgres is unreachable** — your unit/HTTP runs aren't blocked by a missing container. |
| 3 — HTTP | `tests/http/` | none | <1s | All 14 `auth/middleware.py` dispatch branches via FastAPI TestClient. |
| YAML | `tests/yaml/` | none | ~1s | `tools/*.yaml` schema validation (existing). |

**Real DB, no mocks** — see the `MEMORY.md` rule on mock/prod divergence. Tier 2 hits `agentos-db:5432`; never substitute SQLite. Per-test isolation is via `TRUNCATE … RESTART IDENTITY CASCADE` on `system_connections, api_keys` (savepoint-rollback was tried first; SQLAlchemy's StaticPool + `engine.begin()` silently committed past the outer transaction).

**`@pytest.mark.requires_mcp`** — opt-in marker for tests that need the live `ibmi-mcp-server`. The collection hook in `tests/integration/conftest.py` probes `/healthz` and skips marked tests when MCP is unreachable; CI never runs them.

**CI** — `.github/workflows/tests.yml` runs two jobs on every PR: `unit-and-http` (with the 85% gate on the 6 tier-1 files via `coverage report --include=...,--fail-under=85`) and `integration` (with an `agnohq/pgvector:18` service container, `requires_mcp` skipped). Both must be green to merge.

**Adding new tests** — match the tier:
- Pure function / data transform → `tests/unit/`
- Code that hits Postgres, the file system, or external services → `tests/integration/` (use the `bound_engine` and `make_api_key` fixtures in `tests/integration/conftest.py`)
- Code that runs as part of FastAPI request handling → `tests/http/` (use `build_app` from `tests/http/conftest.py`)

When extracting a new pure helper from a service module, prefer to test it in tier 1 before relying on the integration tier — tier 1 runs without Docker and gates on coverage.

## Documentation

Detailed docs in [`docs/`](docs/):

| Document | Focus |
|----------|-------|
| [`docs/architecture.md`](docs/architecture.md) | Services, model config, tool pipeline, storage |
| [`docs/config.md`](docs/config.md) | Env var reference — local Docker, Railway, ixora-cli - make sure to update when adding new env vars! | 
| [`docs/agents.md`](docs/agents.md) | Agent pattern, shared blocks, inventory |
| [`docs/teams.md`](docs/teams.md) | Team coordination, routing rules |
| [`docs/registry.md`](docs/registry.md) | Agno Registry, MCP rehydration |
| [`docs/agent-builder.md`](docs/agent-builder.md) | Agent builder, IBM i CLI toolkit, YAML tools |
| [`docs/deployment.md`](docs/deployment.md) | Registry, dependency resolution, YAML config |
| [`docs/docker-guide.md`](docs/docker-guide.md) | Docker/Podman setup, profiles |
| [`docs/learning.md`](docs/learning.md) | Shared knowledge + agent learning |
| [`docs/knowledge.md`](docs/knowledge.md) | Curated knowledge bases |
| [`auth/README.md`](auth/README.md) | API keys, multi-user auth |

## Conventions

- **Line length**: 88 characters (ruff + mypy in `pyproject.toml`)
- **MCP URL**: `http://ibmi-mcp-server:3010/mcp` in Docker; `cli.py` auto-overrides to `http://localhost:3010/mcp`
- **`.project/`**: Gitignored scratch space for drafts and generated artifacts

The `_archive/` directory contains experimental agents not in the main inventory.

## CI Pipeline

Two workflows gate every PR:

- **`tests.yml`** — `unit-and-http` job (with 85% coverage gate on tier-1 files) + `integration` job (Postgres service container, `requires_mcp` skipped). Both must pass to merge.
- **`docker-images.yml`** — selective image builds, described below.

The `docker-images.yml` workflow uses selective builds — only rebuilds images for services whose source files changed since the previous tag. Unchanged images are re-tagged (zero rebuild).

**Change detection filters** (dorny/paths-filter, SHA-pinned):
- `api`: `app/`, `agents/`, `auth/`, `db/`, `knowledge/`, `learning/`, `teams/`, `workflows/`, `scripts/`, `tools/`, `Dockerfile`, `pyproject.toml` — **when adding new API-related modules, update this filter in `docker-images.yml`**
- `ui`: `carbon-ui/`
- `mcp`: `tools/*.yaml`, `tools/toolsets.json`, `Dockerfile.mcp-tools`
- `db`: `Dockerfile.pgvector`
- `infra`: `.github/workflows/**`, `Dockerfile*`, compose files — triggers full rebuild

**Release workflow**: `release.yml` (`workflow_dispatch`) bumps versions, tags, creates GitHub Releases, and triggers `docker-images.yml` via workflow_dispatch. No extra secrets needed — uses `GITHUB_TOKEN`.

**Release assets**: `versions.json` (per-image digests + changed flags) uploaded to each GitHub Release.
