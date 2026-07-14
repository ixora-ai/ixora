# CLAUDE.md

Ixora is a multi-agent AI platform for IBM i systems built on **Agno AgentOS** — specialized agents for security auditing, database queries, system health, and work management, coordinated by teams and backed by a learning system.

Stack: Python 3.12+ (FastAPI/AgentOS) · Next.js 16 frontend (IBM Carbon) · PostgreSQL + pgvector · IBM i MCP server · Docker Compose. Detailed architecture lives in [`docs/architecture.md`](docs/architecture.md).

## Working style

General engineering principles — think before coding, simplicity first, surgical changes, goal-driven verification — live in the always-on user-level guide and are not repeated here. **This file owns platform-specific mechanics;** workspace orientation and cross-repo conventions live in the workspace-root `CLAUDE.md`. Don't restate the same fact in both files.

**When the user says "just X", do only X and stop** — output the literal deliverable, not a generalization of it:
- Asked to *print/show* a command → print it. Never wrap it in a script or helper.
- Asked to edit a skill/config → change only the named lines. Don't add new config sections/options or expand a skill's tool surface beyond the ask.
- Asked to make instructions less prescriptive → cut content; don't rewrite into something longer.

If you think more is warranted, propose it in one sentence instead of building it.


## Architecture

```
carbon-ui (:3000) → agentos-api (:8000) → ibmi-mcp-server (:3010) → IBM i
                          ↕                         ↕
                     agentos-db (:5432)     tools/*.yaml → toolsets.json
```

Components are **agents, teams, workflows, knowledge** — declared in the component registry under `app/packs/`, which `app/factory.py` loads at startup to resolve dependencies and construct them. `AGENT_ID` is a module-level string constant: it names the agent and selects its instruction file. **Read the registry before adding or changing a component** — its shape evolves; don't work from a description here.

The agent two-variant pattern (main + team-member deep-copy) is documented in [`docs/agents.md`](docs/agents.md); `agents/ibmi_sysadmin_agent.py` is the canonical example. Team coordination in [`docs/teams.md`](docs/teams.md), registry mechanics in [`docs/registry.md`](docs/registry.md).

`tools/*.yaml` → `parse_mcp_tools.py` → `tools/toolsets.json` → `ixora_tools()` → MCP server.

Model config priority: `agent_models.yaml` per-agent overrides → env vars (`IXORA_AGENT_MODEL`, `IXORA_TEAM_MODEL`) → defaults (`claude-sonnet-4-6`, `claude-haiku-4-5`).

## Ixora / MCP / CLI Topology

The ixora CLI, the ibmi CLI, and the MCP endpoint are facets of **one configured instance** — not separate systems. The CLI talks to the same AgentOS instance ixora exposes via MCP; MCP only changes *where* a `run_tool` call is routed (to the MCP server vs. executed directly), not *whether* a separate backend exists — keep a single `run_tool`. Use the **ibmi CLI shipped with the container** for IBM i work (it targets the ixora-configured system) and the **ixora CLI** for ixora. Confirm topology via the `use-ixora` skill before hunting for a separate MCP server or container.

## Local Development

```bash
docker compose up -d                  # full stack
docker compose restart agentos-api    # pick up Python edits (uvicorn reload is unreliable for new files / startup modules)
```

Healthchecks: `agentos-api` → `http://localhost:8000/health`, `ibmi-mcp-server` → `http://localhost:3010/healthz`, `agentos-db` → `pg_isready -U ai` on `:5432`.

To talk to the **running** AgentOS API — list agents/teams, run them, inspect traces, tail sessions — use the **`ixora` CLI** (`ixora agents`, `ixora teams`, `ixora traces`, `ixora sessions`); the **`use-ixora` skill** documents the surface. Prefer it over ad-hoc `curl`/`httpx` for status, agent/team runs, and trace inspection.

Runtime commands resolve their AgentOS target from `~/.ixora/ixora-systems.yaml` — implicitly when only one instance is available, otherwise via `-i, --instance <name>`. Per-instance `SYSTEM_<ID>_AGENTOS_KEY` in `~/.ixora/.env` is optional (empty/absent → unauthenticated, the default for local). Instances are either **managed** (ixora-provisioned compose stacks) or **external** (any AgentOS-compatible URL ixora doesn't lifecycle-manage); an external always counts as available. **Don't restate the CLI's flags or subcommands here** — they drift. Run `ixora <cmd> --help`, or read the `use-ixora` skill, which owns the current surface.

For agent-only loops without the API server: `uv run python cli.py --agent assistant`. `cli.py` auto-overrides the MCP URL to `localhost:3010/mcp`.

MCP auth modes — `static` shares one credential set across requests; `ibmi` hands each request its own creds via `LazyMCPTools` (see `agents/utils/lazy_mcp.py`, `auth/mcp_tokens.py`). The two modes are not interchangeable; check which one the deployment is using before debugging auth.

## Testing

| Tier | Path | Infra | Speed | Purpose |
|------|------|-------|-------|---------|
| 1 — Unit | `tests/unit/` | none | ~2s | Pure functions; **coverage-gated at 85%** |
| 2 — Integration | `tests/integration/` | real Postgres (+ optional MCP) | ~2s | Auth services, MCP token exchange, learning storage, factory smoke |
| 3 — HTTP | `tests/http/` | none | <1s | All 14 `auth/middleware.py` dispatch branches via FastAPI TestClient |
| YAML | `tests/yaml/` | none | ~1s | `tools/*.yaml` schema validation |

Tier selection: pure functions / data transforms → tier 1. Postgres / file-system / external services → tier 2 (use `bound_engine`, `make_api_key` fixtures). FastAPI request handling, middleware branches, route changes → tier 3 (use `build_app` from `tests/http/conftest.py`). Real DB, no mocks — tier 2 hits `agentos-db:5432`, never SQLite.

`@pytest.mark.requires_mcp` is opt-in; the conftest skip-probe drops marked tests when MCP is unreachable. CI never runs them.

## Working in This Repo

**Ground new code in an existing analogous pattern before drafting.** Canonical examples:
- Agent module → `agents/ibmi_sysadmin_agent.py` (two-variant + `ixora_tools()` + `web_tools()` + namespaced learning)
- Knowledge insertion → `knowledge/security/knowledge_base.py` (correct metadata wiring; path-based inserts that leave metadata NULL are a recurring trap)
- Auth / MCP wiring → `auth/middleware.py` + `auth/mcp_tokens.py` (RSA + AES-256-GCM credential exchange, 14-branch dispatch)

**Lean on Agno featrues and APIs**: Use Agno Code and APIs before handrolling your own code

**When multiple paths exist** — CLI vs MCP vs API; sandbox vs real install; static vs `ibmi` MCP mode — name the chosen path before tooling up, rather than picking silently. Mid-flight redirects are the most common interrupt mode in this repo.

**Scope every search and read to the target the user named.** When the user points at a specific repo, directory, venv, skill, or subsystem, search only there — never fall back to a whole-filesystem scan. Use the local project venv, not global/miniforge installs, unless told otherwise. When the named target is ambiguous (which skill? which API?), echo back the exact path/component you're about to open before reading.

**Act before investigating.** For "how do I" / "add a way to X" / "just do X" requests, take the simplest direct action first; open source or test files only if that fails — asked for a prompt, return the prompt rather than reading the code that consumes it. When a debugging hypothesis or probe stops being productive, stop and confirm direction instead of chasing it; if a run is a dead end, file an issue for the record. And **perform git/ops actions yourself** — when asked to pull, checkout, commit, push, push a tag, or restart a service, run the exact operation and complete the full sequence ("checkout, apply edits, commit" = all three) rather than printing a command for the user. Use the literal verb: `checkout` ≠ `reset` (the global git push-permission rules still apply).

**Validation gate before commit** — `make lint` (ruff format check + ruff check + mypy), `make test-cov` (tier 1 + 3 with the 85% gate), `make test-integration` (tier 2 against `docker compose up -d agentos-db`). `./scripts/format.sh` and `./scripts/validate.sh` are the lower-level equivalents; run lint after every code change and `./scripts/validate.sh` before pushing. The same gates run in CI; a green local pass is the point of confidence.

**Regenerate-after-edit gates (CI fails if stale).**
- Edit any `tools/*.yaml` → `uv run python parse_mcp_tools.py` (compiles `tools/toolsets.json`).
- Edit the registry/component list → `make manifest` (writes `app/config/deployments/manifest.json`; `make manifest-check` gates).
- Edit typed config in `config/*.py` → `make sync-env` (writes `example.env`; `make sync-env-check` gates).
- Edit `pyproject.toml` deps → `./scripts/generate_requirements.sh`, then `docker compose build agentos-api`. Keep `uv.lock` in sync with `requirements.txt`.

**Adding an agent:** create `agents/<name>.py` + `agents/instructions/<id>.md`, register it in the component registry under `app/packs/`, then add rows to `docs/agents.md` and `docs/deployment.md`. Copy the shape of an existing registry entry rather than a description here.

**Verify against the live local stack — not just the gate.** Before claiming a feature or change works, exercise it end-to-end against the running `docker compose` stack (`docker compose up -d`; `docker compose restart agentos-api` after Python edits; the stack must be healthy first). A green validation gate is **not** end-to-end verification. The only exception is when the user explicitly asks for a sandbox.

**Test agents/teams/workflows through the `ixora` CLI** (`ixora agents run`, `ixora teams run`, `ixora workflows run`) via the `use-ixora` skill — never ad-hoc `curl`, the MCP server, or the raw AgentOS API. Reserve the `ibmi` CLI for IBM i SQL/schema work.

**Commit atomically.** One logical change per commit — never bundle an unrelated refactor with a behavior change. Use conventional-commit prefixes (`feat`/`fix`/`docs`/`chore`/`refactor`); a PR squash is not an excuse for a messy in-PR history.

Other invariants: use `gh` for all GitHub operations and `uv run` for every Python command. `make help` lists every target.

## Key Files

- `app/packs/` — component registry: what is deployable and how it is assembled (single source of truth)
- `app/factory.py` — startup loader; resolves the deployment config
- `auth/middleware.py` — API key auth + MCP connection dispatch
- `auth/mcp_tokens.py` — encrypted credential exchange with the MCP server
- `agents/utils/lazy_mcp.py` — deferred MCP connection for per-request auth
- `parse_mcp_tools.py` — `tools/*.yaml` → `tools/toolsets.json`

## Conventions

- Line length 88 (ruff + mypy in `pyproject.toml`). Mypy does not type-check tests.
- **Prefer sync over async** unless async is genuinely needed (agno's auto-init usually makes it unnecessary).
- **Centralized config**: read env once, build a single frozen object, import the `config.settings` singleton. Don't instantiate new config objects or mutate config on the fly. If a pattern exists only for tests, change the tests.
- MCP URL: `http://ibmi-mcp-server:3010/mcp` in Docker; `cli.py` overrides to `localhost`
- `.project/` is gitignored scratch; `_archive/` holds experimental agents not in the main inventory
- Generated artifacts go in dedicated dirs, never the repo root: project docs/HTML → `.project/docs` and `.project/html`; ixora instruction `.md` files → `~/.ixora/`. If no destination is given, find an existing docs dir before defaulting to root.

## Detailed Docs

| Doc | Focus |
|-----|-------|
| [`docs/architecture.md`](docs/architecture.md) | Services, model config, tool pipeline, storage |
| [`docs/agents.md`](docs/agents.md) | Agent pattern, shared blocks, inventory |
| [`docs/teams.md`](docs/teams.md) | Team coordination, routing rules |
| [`docs/registry.md`](docs/registry.md) | Registry mechanics, MCP rehydration |
| [`docs/deployment.md`](docs/deployment.md) | YAML config, dependency resolution, CI |
| [`docs/config.md`](docs/config.md) | Env var reference (local, Railway, CLI) |
| [`docs/docker-guide.md`](docs/docker-guide.md) | Docker/Podman setup, profiles |
| [`docs/knowledge.md`](docs/knowledge.md) · [`docs/learning.md`](docs/learning.md) | Curated KB + agent learning |
| [`auth/README.md`](auth/README.md) | API keys, multi-user auth |
