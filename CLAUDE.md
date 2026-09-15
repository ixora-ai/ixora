# CLAUDE.md

Ixora is a multi-agent AI platform for IBM i built on **Agno AgentOS** — specialized agents for security auditing, database queries, system health, and work management, coordinated by teams and backed by a learning system.

Python 3.12+ · FastAPI/AgentOS · Next.js/Carbon UI · Postgres+pgvector · Docker Compose. **Prefix every Python command with `uv run`.** This file owns platform mechanics; workspace orientation and cross-repo conventions live in the workspace-root `CLAUDE.md`.

## Architecture

`carbon-ui` (:3000) → `agentos-api` (:8000) → `ibmi-mcp-server` (:3010) → IBM i, with `agentos-db` (Postgres+pgvector, :5432) behind the API.

Components — agents, teams, workflows, knowledge — are declared in the component registry under `app/packs/`, which `app/factory.py` loads at startup. **Work from the registry code, not a description of it**: before adding or changing a component, read an existing pack entry and copy its shape (`agents/ibmi_sysadmin_agent.py` is the canonical agent). New components also get rows in `docs/agents.md` and `docs/deployment.md`.

The `ixora` CLI, the `ibmi` CLI, and the MCP endpoint are facets of **one configured instance**, not separate systems — confirm topology via the `use-ixora` skill before hunting for a separate server or container.

Lean on Agno's own APIs and patterns before hand-rolling — the `agno-style` skill covers which idioms to borrow (and which are over-engineering at this scale).

## Local dev stack

```bash
docker compose up -d                    # full stack; profiles: auth, rag, multi (see compose.yaml)
docker compose restart agentos-api      # required after Python edits — no hot reload by default (UVICORN_RELOAD=1 opts in)
```

`agentos-api` serves `/health` and, like `ibmi-mcp-server`, carries a compose-level healthcheck — when scripting a wait, read `docker inspect --format '{{.State.Health.Status}}'` (or use `depends_on: condition: service_healthy`) rather than polling `/health`.

**Verify changes end-to-end against this running stack** — green lint/tests are not verification. Drive the running AgentOS through the `ixora` CLI (`agents run`, `teams run`, `traces`, `sessions`); the `use-ixora` skill owns that surface — discover flags with `--help`, don't restate them here. For raw HTTP API access (scripts, integrations), base URL and auth are in `docs/architecture.md`.

## Testing & gates

Pick the test tier by dependency: pure logic → `tests/unit/` (85% coverage gate) · Postgres/fs/external → `tests/integration/` (real Postgres at `agentos-db:5432`, never SQLite) · FastAPI routes/middleware → `tests/http/` (`build_app` fixture) · tool YAML → `tests/yaml/`. `make lint` / `make test-*` mirror CI; `make help` lists everything. Tests never see the repo-root `.env` — `tests/conftest.py` disables pydantic-settings' `env_file` before collection — so a test that needs a value sets it with `monkeypatch.setenv`, and a failure that depends on your checkout's `.env` is a bug, not something to work around. MCP-dependent tests are opt-in via `@pytest.mark.requires_mcp` (CI skips them). The integration tier reuses `agentos_test` across runs and migrates agno's tables into it at bootstrap; if that migration ever fails after an agno upgrade, `make reset-test-db` drops and re-creates the database.

Regenerate-after-edit gates — CI fails if these are stale:
- `tools/*.yaml` → `uv run python parse_mcp_tools.py`
- registry/component list → `make manifest`
- typed config in `config/*.py` → `make sync-env`

Not CI-checked, so regenerate by hand: `pyproject.toml` deps → `uv lock`, then `./scripts/generate_requirements.sh`, then rebuild the image.

## Gotchas

- Model IDs and defaults drift — never inline them from memory; the resolution order lives in `docs/config.md`.
- MCP auth has two non-interchangeable modes, `static` and `ibmi` (per-request creds) — check which one the deployment uses before debugging auth.
- Knowledge inserts: path-based inserts silently leave metadata NULL — follow `knowledge/security/knowledge_base.py`.
- Schema upgrades run at boot, not from a deploy script: `db/migrate.py:migrate_databases()` fires in `app/main.py` / `app/multi_main.py` before the first `create_agent_os()`, covering the main DB, each `*_contents` DB, and the `user_id` column pre-3.0 PgVector tables need for scoped search. Any new database or vector table gets added there — agno's own migrate route reaches neither. See `docs/architecture.md` → Boot migration.
- Config is a frozen singleton (`config.settings`): read env once at startup; never instantiate or mutate config ad hoc.
- Prefer sync over async — agno's auto-init usually makes async unnecessary.
- `.agents/skills/` is tooling for coding agents working on this repo; `.skills/` is the runtime skill payload shipped to the platform's own agents. Two trees, two audiences.
- `_archive/` is excluded from lint/coverage — never put production agents there. `.project/` is gitignored scratch.

## Detailed docs

| Doc | Focus |
|-----|-------|
| `docs/architecture.md` | Services, model config, tool pipeline, storage, API auth |
| `docs/agents.md` | Agent pattern (two-variant), shared blocks, inventory |
| `docs/teams.md` | Team coordination, routing |
| `docs/registry.md` | Registry mechanics, MCP rehydration |
| `docs/deployment.md` | YAML config, dependency resolution, CI |
| `docs/config.md` | Env var reference |
| `docs/docker-guide.md` | Docker/Podman setup, profiles |
| `docs/knowledge.md` · `docs/learning.md` | Curated KB + agent learning |
| `auth/README.md` | API keys, multi-user auth |
