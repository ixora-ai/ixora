# CLAUDE.md

Ixora is a multi-agent AI platform for IBM i built on **Agno AgentOS** — specialized agents for security auditing, database queries, system health, and work management, coordinated by teams and backed by a learning system.

Python 3.12+ · FastAPI/AgentOS · Next.js/Carbon UI · Postgres+pgvector · Docker Compose. **Prefix every Python command with `uv run`.** This file owns platform mechanics; workspace orientation and cross-repo conventions live in the workspace-root `CLAUDE.md`.

## Architecture

`carbon-ui` (:3000) → `agentos-api` (:8000) → IBM i (Mapepire, :8076), with `agentos-db` (Postgres+pgvector, :5432) behind the API. Three services, no MCP container: every IBM i tool call runs in-process through `IBMiToolkit` (`agents/tools/ibmi/`) and its Mapepire backend (`agents/tools/ibmi/backends/mapepire.py`, wire client in `mapepire/`).

Components — agents, teams, workflows, knowledge — are declared in the component registry under `app/packs/`, which `app/factory.py` loads at startup. **Work from the registry code, not a description of it**: before adding or changing a component, read an existing pack entry and copy its shape (`agents/ibmi_sysadmin_agent.py` is the canonical agent). New components also get rows in `docs/agents.md` and `docs/deployment.md`.

The `ixora` CLI drives the running AgentOS; the `ibmi` CLI is a host-side dev tool for exploring the same IBM i (the `ibmi-cli` skill), not something the platform bundles or calls. Confirm topology via the `use-ixora` skill before hunting for a separate server or container.

Lean on Agno's own APIs and patterns before hand-rolling — the `agno-style` skill covers which idioms to borrow (and which are over-engineering at this scale).

## Local dev stack

```bash
docker compose up -d                    # full stack; profile: rag (see compose.yaml)
docker compose restart agentos-api      # required after Python edits — no hot reload by default (UVICORN_RELOAD=1 opts in)
```

`agentos-api` serves `/health` and carries a compose-level healthcheck — when scripting a wait, read `docker inspect --format '{{.State.Health.Status}}'` (or use `depends_on: condition: service_healthy`) rather than polling `/health`.

**Verify changes end-to-end against this running stack** — green lint/tests are not verification. Drive the running AgentOS through the `ixora` CLI (`agents run`, `teams run`, `traces`, `sessions`); the `use-ixora` skill owns that surface — discover flags with `--help`, don't restate them here. For raw HTTP API access (scripts, integrations), base URL and auth are in `docs/architecture.md`.

## Testing & gates

Pick the test tier by dependency: pure logic → `tests/unit/` (85% coverage gate) · Postgres/fs/external → `tests/integration/` (real Postgres at `agentos-db:5432`, never SQLite) · FastAPI routes/middleware → `tests/http/` (`build_app` fixture) · toolkit/preflight → `tests/tools/` · tool YAML → `tests/yaml/` · registry → `tests/registry/` (needs Postgres, runs with the integration job) · a real IBM i → `tests/live/` (`@pytest.mark.requires_ibmi`, needs `DB2i_HOST/USER/PASS`, auto-skips; `make test-live`). `make lint` / `make test-*` mirror CI; `make help` lists everything. Tests never see the repo-root `.env` — `tests/conftest.py` disables pydantic-settings' `env_file` before collection — so a test that needs a value sets it with `monkeypatch.setenv`, and a failure that depends on your checkout's `.env` is a bug, not something to work around. The integration tier reuses `agentos_test` across runs and migrates agno's tables into it at bootstrap; if that migration ever fails after an agno upgrade, `make reset-test-db` drops and re-creates the database.

Regenerate-after-edit gates — CI fails if these are stale:
- registry/component list → `make manifest`
- agent manifest schema → `make manifest-schema`

Not CI-checked, so regenerate by hand: `tools/*.yaml` → `uv run python parse_mcp_tools.py` · typed config in `config/*.py` → `make sync-env` (`make sync-env-check` verifies) · `pyproject.toml` deps → `uv lock`, then `./scripts/generate_requirements.sh`, then rebuild the image.

## Gotchas

- Model IDs and defaults drift — never inline them from memory; the resolution order lives in `docs/config.md`.
- Auth is `IXORA_AUTH=token` (default: agno's `AuthMiddleware` verifies an access JWT, exchanged from an `ixp_` sign-in key at `POST /auth/token`, or an `agno_pat_` service-account token; `auth/caller.py` resolves the principal and ixora's route scopes) or `none` (local dev, `RUNTIME_ENV=dev` and loopback `Host`/`Origin` only: every request is the `local` admin). IBM i credentials never come from the environment: an agent's tool call runs on the stored connection bound to its profile slot (on the caller's default instead when the binding allows override), else on the caller's default connection when the agent is theirs or code-defined (`runtime.resolve.resolve_target`); scheduled runs use bindings only. The agent runtime model is in `docs/agent-runtime/`; for auth, connections and the vault, see `docs/auth/`.
- Roles are agno managed roles (`auth/roles.py`) in the main database (`ai.agno_authz_*`), not a column of `ixora.principals`. Write them only through ixora's routes and `PrincipalService`, which run the guards and the service-account resync; agno's `/authz` writes answer `403 authz_read_only`. A token carries no scopes except an admin's `agent_os:admin`, and `auth/caller.py` reads the person's role on each request. agno never applies a role to an `agno_pat_` token, so a service account's stored scopes are the meet of its role and its owner's (`auth/service_accounts.py:resync`). agno's audit trail (change and decision) is on in token mode and admin-readable only (`ixora audit`).
- Mapepire pools live in process memory (one per connection and credential version, LRU-bounded, drained on shutdown) — the API runs a single uvicorn worker. Each connection's JDBC `access` option (default `read call`) is the read-only floor for its jobs; `access=all` opens writes and lifts the statement gate on the confirmation-gated tools, but `run_tool` runs only one SELECT, WITH or VALUES statement on every connection (anything else must be declared `security.readOnly: false`).
- Knowledge inserts: path-based inserts silently leave metadata NULL — follow `knowledge/security/knowledge_base.py`.
- Schema upgrades run at boot, not from a deploy script: `db/migrate.py:migrate_databases()` fires in `app/main.py` before the first `create_agent_os()`, covering the main DB, each `*_contents` DB, and the `user_id` column pre-3.0 PgVector tables need for scoped search. Any new database or vector table gets added there — agno's own migrate route reaches neither. agno's authorization tables are created first (`db/migrate.py:ensure_authz_tables`, also called by the instance-secret export, the boot's first `ixora` sync), because that sync moves data into them. The `ixora` schema (`db/tables.py`) syncs only when its stored fingerprint differs from the definitions: new tables, columns, indexes, unique constraints, foreign keys, and check-constraint changes apply on their own; a rename, a drop, a data move, a NOT NULL column without a default, or a change to an existing column's type, nullability, or default, or to an existing index, unique constraint, or foreign key needs an explicit step in `_plan` and a `SYNC_STEPS` bump. `python -m db.migrate [--check]` syncs, or prints the sync, by hand. See `docs/architecture.md` → Boot migration.
- Config is a frozen singleton (`config.settings`): read env once at startup; never instantiate or mutate config ad hoc.
- Prefer sync over async — agno's auto-init usually makes async unnecessary.
- `.agents/skills/` is tooling for coding agents working on this repo; `.skills/` is the runtime skill payload shipped to the platform's own agents. Two trees, two audiences.
- `_archive/` is excluded from lint/coverage — never put production agents there. `.project/` is gitignored scratch.

## Detailed docs

| Doc | Focus |
|-----|-------|
| `docs/README.md` | Index of every platform doc |
| `docs/architecture.md` | Services, IBM i execution, model config, tool pipeline, storage, API auth |
| `docs/agents.md` | Agent pattern (two-variant), shared blocks, inventory |
| `docs/agent-builder.md` | Manifest agents: format, apply and diff, versions, SQL tool YAML |
| `docs/teams.md` | Team coordination, routing |
| `docs/registry.md` | Registry contents, tool rehydration, skills on load |
| `docs/deployment.md` | Pack selection, dependency resolution, artifact index |
| `docs/config.md` | Env var reference |
| `docs/docker-guide.md` | Docker/Podman setup, profiles |
| `docs/knowledge.md` · `docs/learning.md` | Curated KB + agent learning |
| `docs/auth/` | Auth architecture, connections, vault strategies, operations, security model, reference |
| `auth/README.md` | Auth module reference: routes, refusals, module layout |
| `docs/agent-runtime/` | Connections, bindings, default connections, vault; decision log and threat model |
