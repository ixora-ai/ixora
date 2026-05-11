# CLAUDE.md

Ixora is a multi-agent AI platform for IBM i systems built on **Agno AgentOS** — specialized agents for security auditing, database queries, system health, and work management, coordinated by teams and backed by a learning system.

Stack: Python 3.12+ (FastAPI/AgentOS) · Next.js 16 frontend (IBM Carbon) · PostgreSQL + pgvector · IBM i MCP server · Docker Compose. Detailed architecture lives in [`docs/architecture.md`](docs/architecture.md).

**Tradeoff:** These guidelines bias toward caution over speed. For trivial tasks, use judgment.

## 1. Think Before Coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:
- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them - don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

## 2. Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

## 3. Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it - don't delete it.

When your changes create orphans:
- Remove imports/variables/functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: Every changed line should trace directly to the user's request.

## 4. Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:
- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass before and after"

For multi-step tasks, state a brief plan:
```
1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
```

Strong success criteria let you loop independently. Weak criteria ("make it work") require constant clarification.

---

**These guidelines are working if:** fewer unnecessary changes in diffs, fewer rewrites due to overcomplication, and clarifying questions come before implementation rather than after mistakes.


## Architecture

```
carbon-ui (:3000) → agentos-api (:8000) → ibmi-mcp-server (:3010) → IBM i
                          ↕                         ↕
                     agentos-db (:5432)     tools/*.yaml → toolsets.json
```

Components are **agents, teams, workflows, knowledge** — all declared in `app/registry.py` (single source of truth). At startup `app/factory.py` reads `app/config/deployments/full.yaml`, resolves dependencies, and loads modules via `importlib`. `AGENT_ID` must be a simple string assignment at module level (extracted via AST).

The agent two-variant pattern (main + team-member deep-copy) is documented in [`docs/agents.md`](docs/agents.md); `agents/system_health.py` is the canonical example. Team coordination in [`docs/teams.md`](docs/teams.md), registry mechanics in [`docs/registry.md`](docs/registry.md).

`tools/*.yaml` → `parse_mcp_tools.py` → `tools/toolsets.json` → `ixora_tools()` → MCP server. Regenerate the JSON after editing any YAML.

Model config priority: `agent_models.yaml` per-agent overrides → env vars (`IXORA_AGENT_MODEL`, `IXORA_TEAM_MODEL`) → defaults (`claude-sonnet-4-6`, `claude-haiku-4-5`).

## Local Development

```bash
docker compose up -d                  # full stack
docker compose restart agentos-api    # pick up Python edits (uvicorn reload is unreliable for new files / startup modules)
```

Healthchecks: `agentos-api` → `http://localhost:8000/healthz`, `ibmi-mcp-server` → `http://localhost:3010/health`, `agentos-db` → `pg_isready -U ai` on `:5432`.

To talk to the **running** AgentOS API — list agents/teams, run them, inspect traces, tail sessions — invoke the **`agno-cli` skill** (`.claude/skills/agno-cli/SKILL.md`). Prefer it over ad-hoc `curl`/`httpx` for status, agent/team runs, and trace inspection.

For agent-only loops without the API server: `uv run python cli.py --agent text2sql`. `cli.py` auto-overrides the MCP URL to `localhost:3010/mcp`.

MCP auth modes — `static` shares one credential set across requests; `ibmi` hands each request its own creds via `LazyMCPTools` (see `agents/utils/lazy_mcp.py`, `auth/mcp_tokens.py`). The two modes are not interchangeable; check which one the deployment is using before debugging auth.

## ixora-cli (deployment client)

[`../ixora-cli/`](../ixora-cli) is the standalone npm package (`@ibm/ixora`) that end users run to deploy this stack — a TypeScript/Commander CLI that wraps Docker Compose. It is **not** part of this repo; it's a sibling working directory with its own git remote (`ibmi-agi/ixora-cli`).

It owns the *operator* surface — `ixora install | start | stop | restart | status | upgrade | uninstall | logs | config | system` — and persists user config to `~/.ixora/.env`. Two independent axes:
- `--profile` (stack shape): `full` (DB + API + MCP + Carbon UI), `mcp` (DB + API + MCP, no UI; old alias `api`), `cli` (DB + API only — sets `IXORA_CLI_MODE=true` so agents reach IBM i via the bundled `ibmi` CLI, no MCP container).
- `--agent-profile` (which agents the API loads): `full | sql-services | security | knowledge` — maps to this repo's `app/config/deployments/*.yaml`.

Per-system DB isolation: each configured IBM i system gets its own `ai_<id>` Postgres database inside the shared `agentos-db` container (override with `IXORA_DB_ISOLATION=shared`).

When changing things this CLI depends on — deployment YAML names, env var names (`IXORA_CLI_MODE`, `IXORA_DB_ISOLATION`, `SYSTEM_<ID>_*`), compose service names, image tags, healthcheck endpoints — keep them in sync with `ixora-cli/src/`. Detailed user docs: `ixora-cli/IXORA_QUICKSTART.md`.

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
- Agent module → `agents/system_health.py` (two-variant + `ixora_tools()` + `web_tools()` + namespaced learning)
- Knowledge insertion → `knowledge/security/knowledge_base.py` (correct metadata wiring; path-based inserts that leave metadata NULL are a recurring trap)
- Auth / MCP wiring → `auth/middleware.py` + `auth/mcp_tokens.py` (RSA + AES-256-GCM credential exchange, 14-branch dispatch)

**When multiple paths exist** — CLI vs MCP vs API; sandbox vs real install; static vs `ibmi` MCP mode — name the chosen path before tooling up, rather than picking silently. Mid-flight redirects are the most common interrupt mode in this repo.

**Validation gate before commit** — `make lint` (ruff format check + ruff check + mypy), `make test-cov` (tier 1 + 3 with the 85% gate), `make test-integration` (tier 2 against `docker compose up -d agentos-db`). The same gates run in CI; a green local pass is the point of confidence.

Other invariants: use `gh` for all GitHub operations, `uv run` for every Python command, regenerate `tools/toolsets.json` after editing any `tools/*.yaml`. `make help` lists every target.

## Key Files

- `app/registry.py` — component declarations (single source of truth)
- `app/factory.py` — startup loader; resolves the deployment YAML
- `auth/middleware.py` — API key auth + MCP connection dispatch
- `auth/mcp_tokens.py` — encrypted credential exchange with the MCP server
- `agents/utils/lazy_mcp.py` — deferred MCP connection for per-request auth
- `parse_mcp_tools.py` — `tools/*.yaml` → `tools/toolsets.json`

## Conventions

- Line length 88 (ruff + mypy in `pyproject.toml`)
- MCP URL: `http://ibmi-mcp-server:3010/mcp` in Docker; `cli.py` overrides to `localhost`
- `.project/` is gitignored scratch; `_archive/` holds experimental agents not in the main inventory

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
