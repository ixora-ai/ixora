---
phase: 260504-cpx
plan: 01
subsystem: agents
tags: [context-provider, mcp, system-health, sub-agent, agno]
requires:
  - agno>=2.6.1 (ships agno.context.ContextProvider)
provides:
  - agents.utils.context_provider.IxoraToolsetProvider
  - agents.utils.context_provider.as_context_provider
  - FastAPI lifespan wiring for IxoraToolsetProviders
affects:
  - agents/system_health.py (migrated to wrapped surface)
  - agents/instructions/ibmi-system-health.md (caller, shrunk)
  - agents/instructions/ibmi-system-health-sub.md (sub-agent, new)
  - app/factory.py (lifespan injection)
  - Makefile + .github/workflows/tests.yml (coverage gate)
tech-stack:
  added: []
  patterns:
    - "Context provider sub-agent wrapping (agno.context.ContextProvider)"
    - "Process-global registry of active providers for lifespan iteration"
key-files:
  created:
    - agents/utils/context_provider.py
    - agents/instructions/ibmi-system-health-sub.md
    - tests/unit/test_context_provider.py
    - .planning/quick/260504-cpx-mcp-context-provider-for-system-health/260504-cpx-SUMMARY.md
  modified:
    - agents/system_health.py
    - agents/instructions/ibmi-system-health.md
    - app/factory.py
    - Makefile
    - .github/workflows/tests.yml
    - pyproject.toml
decisions:
  - "Subclass ContextProvider directly rather than MCPContextProvider — Ixora has one MCP server with N filtered toolsets, so we wrap the MCPTools instance produced by mcp_tools() instead of having the provider build its own."
  - "Process-global _ACTIVE_PROVIDERS registry over per-agent walk — simpler lifespan iteration, acceptable for the pilot's single-process AgentOS."
  - "Sub-agent uses the same Haiku team_model as the team-member variant — cost-bounded, explicit at the agent definition site."
  - "Caller's instructions kept shared blocks (GUARDRAILS, FORMATTING, LEARNING) but dropped DOMAIN_RULES and SQL_POLICY; those moved to the sub-agent's prompt where the actual tool-picking happens."
  - "Adapted to released agno 2.6.1: dropped read/write kwargs that exist only in agno-dev (post-2.6.1)."
metrics:
  duration: ~50min
  completed: 2026-05-04
  tasks_completed: 8
  tests_added: 10
  tests_total: 167
  coverage_module: 100%
  coverage_total: 94%
---

# Phase 260504-cpx Plan 01: MCP Context Provider for System Health Summary

## One-liner

Wrap the IBM i system_health agent's MCP toolset bundle behind a single
`query_ibmi_health(question)` tool routed through a sub-agent — caller surface
drops from ~17 schemas to 2 (1 wrapped + Exa flat).

## What Was Built

### `agents/utils/context_provider.py`

A generic `IxoraToolsetProvider(ContextProvider)` plus a public
`as_context_provider(tools, *, id, instructions, model=None, name=None)` helper.
Wraps any toolkit (MCPTools, LazyMCPTools, Toolkit, callable) — or a list of
them — behind a single `query_<id>(question)` tool whose internal sub-agent
owns the underlying tools.

Key design points:

- **Subclasses `ContextProvider` directly** — Ixora's `mcp_tools()` already
  builds the right `MCPTools`/`LazyMCPTools` with `include_tools=[...]`, so
  we reuse the toolkit instance instead of inheriting agno's
  `MCPContextProvider` (which connects to one MCP server itself).
- **Lazy sub-agent build** — `_aensure_agent()` constructs the inner
  `Agent` on the first `aquery` call; the model is only resolved when
  needed.
- **Lifecycle hooks** — `asetup()` proxies to each toolkit's `connect()`;
  `aclose()` proxies to `close()`. Errors on individual toolkits are
  logged but never propagate, so one stuck toolkit cannot block the rest.
- **Process-global `_ACTIVE_PROVIDERS` registry** — populated by
  `as_context_provider`, walked by the FastAPI lifespan in `app/factory.py`.
  Documented as a pilot-scope simplification.
- **`_run_kwargs_for_sub_agent` propagation** — `aquery` extracts
  `user_id`/`session_id`/`metadata`/`dependencies` from the caller's
  RunContext and forwards them to the sub-agent's `arun`. Matches agno's
  upstream pattern.

### `agents/system_health.py` migration

Caller's `tools=` becomes:
```python
ibmi_health_provider = as_context_provider(
    mcp_tools(["performance", "daily_health"], include_tools=CORE_SQL_TOOLS, ...),
    id="ibmi-health", instructions=SUB_AGENT_INSTRUCTIONS, model=team_model,
)
tools = collect_tools(*ibmi_health_provider.get_tools(), exa_tools())
```

Caller surface verified: 2 entries — `Function(name='query_ibmi_health')` +
`MCPTools(url=...exa.ai...)`. Same shape on the `system_health_team_member`
deep-copied variant.

### Instruction split

- `agents/instructions/ibmi-system-health.md` (caller, ~50 lines) —
  scope routing, "call `query_ibmi_health` for X" pointer, synthesis
  behaviour.
- `agents/instructions/ibmi-system-health-sub.md` (sub-agent, ~80 lines) —
  full mission, in-scope/out-of-scope list, IBM i domain rules, SQL
  execution policy, severity-rated workflow.

### Lifespan wiring (`app/factory.py`)

`_context_provider_lifespan` is an `@asynccontextmanager` that:
- Reads `active_providers()` at FastAPI startup
- Awaits `gather(*[p.asetup() for p in providers], return_exceptions=True)`
- Logs `"MCP context providers ready: N"`
- On shutdown awaits the matching `aclose()` gather

Passed to `AgentOS(..., lifespan=_context_provider_lifespan)`. Agno's
`_combine_app_lifespans` merges it with the framework's existing scheduler
/ MCP-server / DB lifespans.

### Tests (`tests/unit/test_context_provider.py`)

10 tests, all passing:

1. `test_as_context_provider_returns_provider_with_single_tool` — provider
   shape; `get_tools()` returns one tool named `query_<id>`.
2. `test_aquery_routes_through_subagent_and_returns_text` — sub-agent's
   `arun` is called with the question; output text becomes `Answer.text`.
3. `test_mcp_auth_token_contextvar_propagates_into_subagent` — **Q1
   spike, the gating test**. Setting `mcp_auth_token` before `aquery` is
   visible inside the toolkit's `connect()`. **PASSES** with the current
   implementation.
4. `test_query_raises_not_implemented` — sync `query()` is not supported.
5. `test_invalid_id_sanitization` — `id="ibmi health!"` yields tool name
   `query_ibmi_health` (legal Python identifier).
6. `test_asetup_aclose_proxy_to_toolkits` — lifecycle reaches the
   wrapped toolkit's connect/close.
7. `test_status_and_astatus_report_toolkit_count` — sync + async
   `status` reports the correct toolkit count.
8. `test_lifecycle_skips_toolkits_without_connect_or_close` — plain
   callables/Function tools are skipped silently.
9. `test_lifecycle_swallows_toolkit_errors` — one bad toolkit does not
   block the rest.
10. `test_active_providers_returns_snapshot` — `active_providers()` is
    a defensive copy, not the live registry.

### Coverage gate

- `Makefile` (`test-cov` target) — added
  `agents/utils/context_provider.py` to the `--include` list.
- `.github/workflows/tests.yml` (`unit-and-http` job) — same.
- `pyproject.toml` (`tool.coverage.run.source`) — added the module so
  pytest-cov instruments it.

Coverage report:
- `agents/utils/context_provider.py` — **100%** (55/55 stmts).
- TOTAL across all gated files — 94% (well above the 85% gate).

## Research Questions Answered

### Q1 — Does `mcp_auth_token` propagate through `Agent.arun()` into a wrapped `LazyMCPTools.connect()`?

**Answer: YES, with the current agno 2.6.1 / asyncio defaults.**

The tier-1 spike test (`test_mcp_auth_token_contextvar_propagates_into_subagent`)
sets `mcp_auth_token` on the test task, calls `provider.aquery("ping")`,
and asserts the contextvar is visible inside a stub toolkit's `connect()`.
It passes without any explicit `copy_context()` wrap.

Why it works: `Agent.arun` is a regular `async def` method called with
`await`. It does **not** create a fresh asyncio task via `create_task` /
`to_thread`. ContextVars are inherited by awaited coroutines on the same
task, so the value set on the caller's task is visible at every depth.

This means the Railway multi-user auth path (LazyMCPTools reading
`mcp_auth_token` in `_get_auth_headers`) survives the sub-agent hop with
no plumbing changes. The test gates this guarantee — if a future agno
upgrade changes how `arun` schedules work (e.g. background tasks for
hooks), this test will fail and the implementation needs an explicit
`copy_context().run(...)` wrap in `aquery`.

### Q2 — Latency / token-cost delta vs. flat surface?

**Answer: NOT MEASURED in this session.**

End-to-end measurement requires:
- A live `ibmi-mcp-server` reachable on `MCP_URL` with valid IBM i
  credentials (or live Railway connection)
- A live Anthropic API key (`ANTHROPIC_API_KEY`)
- Tracing capture (agno's tracing → console / OTel exporter)

I did not have access to those in this execution. Static evidence
captured in the smoke test confirms the wiring is correct; the user
should run the live measurement next. Plan:

1. `git stash` the migration commits, `docker compose up -d`, run a
   representative prompt: "Give me a full system health check — CPU,
   memory, and top jobs." Capture wall-clock latency, total tokens,
   total $ from the trace.
2. `git stash pop`, `docker compose restart agentos-api`, run the same
   prompt. Capture the same numbers.
3. Compare against the threshold from
   `seeds/context-providers-scale-to-all-agents.md`: <2× latency,
   <1.5× cost. If both clear, scale-out is green-lit.

### Q3 — How does `Agent.deep_copy()` interact with the wrapped tool?

**Answer: Function dataclass is cloned, but the closure (and therefore the provider/sub-agent) is shared by reference.**

Empirical verification in the smoke test:
```
a.tools[0] id=4379645008
b.tools[0] id=4526459632          # different Function objects
a.tools[0].entrypoint is b.tools[0].entrypoint  → True   # same closure
```

agno's `_utils.deep_copy_field` runs `copy.deepcopy` on each tool that
isn't an `MCPTools` subclass. The `query_ibmi_health` tool is a `Function`
(returned by `ContextProvider._query_tool` via `@tool`); deepcopy clones
the dataclass but does **not** rebuild the closure cell — `entrypoint`
keeps pointing at the same `_query` function, which closes over the
original `provider`. Both copies therefore route through the **same
sub-agent instance** and the **same wrapped MCPTools**.

Implications:
- **Local mode** (single MCP connection): safe. One sub-agent, one MCP
  session, both copies share it. This is exactly what we want.
- **Railway mode** (LazyMCPTools per-request reconnect): also safe. The
  contextvar is read at `connect()` time, and the contextvar lives on
  the asyncio task — not on the provider/sub-agent — so per-user
  identity is correct regardless of which deep-copied caller invokes
  the tool.
- **No cross-contamination concern** for the pilot. If we ever spin up
  a per-tenant sub-agent (e.g. for sandboxing), we'd want the deep_copy
  to clone the provider too — that's a future-work flag, not a v1
  blocker.

## Validation Gate Results

CLAUDE.md workflow rule 1 — clean run on all three:

| Step | Result |
|------|--------|
| `uv run ruff check .` | All checks passed |
| `uv run mypy . --config-file pyproject.toml` | No issues found in 109 source files |
| `make test-cov` | 167 tests passed; coverage 94% (gate 85%) |
| `make test-integration` | 50 passed, 1 skipped (`requires_mcp` — expected) |

`app/factory.py` was touched, so per CLAUDE.md the integration tier was
also run. `tests/integration/test_factory_smoke.py` (4 tests) confirms
the AgentOS construction path still works with the new `lifespan=` kwarg.

## Manual Verification — What Was Done vs. What's Left

### Completed (static verification)

- Module imports clean (`uv run python -c "from agents.system_health import ..."` succeeds with Postgres reachable).
- Caller `agent.tools` length is 2 (`Function(query_ibmi_health)` + `MCPTools(exa)`).
- Team-member deep_copy preserves the same shape.
- Provider registry contains exactly the system_health provider after import.
- Wrapped tool name is correctly sanitized: `query_ibmi_health`.

### Not completed (needs Anthropic + IBM i)

- Live trace capture for Q2 latency/cost delta.
- Confirmation that `agentos-api` startup logs `"MCP context providers ready: 1"`
  in `docker compose logs agentos-api`. The lifespan code is in place;
  the user can verify by running `docker compose up -d agentos-api &&
  docker compose logs agentos-api | grep "MCP context providers"`.
- End-to-end prompt round-trip ("Give me a full system health check —
  CPU, memory, and top jobs.") and inspection of the trace to confirm
  the caller picks `query_ibmi_health` and the sub-agent picks the
  underlying MCP tools.

User should run those after pulling this branch:
```bash
docker compose up -d
docker compose logs agentos-api | grep "MCP context providers ready"
# then drive a system_health prompt via the carbon-ui or curl
```

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 3 — Blocking] Released agno 2.6.1 lacks `read`/`write` kwargs on `ContextProvider.__init__`**
- **Found during:** Task 2 (mypy type-check).
- **Issue:** Local agno-dev clone has these kwargs; PyPI 2.6.1 (the pinned
  version) does not. Initial implementation passed `read=True, write=False`
  and mypy raised `Unexpected keyword argument`.
- **Fix:** Dropped the `read`/`write` arguments from the `super().__init__`
  call. Provider remains read-only by virtue of not overriding `aupdate`
  (which raises `NotImplementedError` from the base class).
- **Files modified:** `agents/utils/context_provider.py`.
- **Commit:** `b30f41d`.

### Auto-added (Rule 2 — missing critical functionality)

**1. Lifecycle skips toolkits without `connect`/`close`**
- The `getattr(tk, "connect", None)` guard was added during the initial
  Task 2 design (not a discovery during execution). It exists so
  callable tools and `Function`-style tools can be passed alongside
  MCPTools without breaking `asetup`/`aclose`. Tested in
  `test_lifecycle_skips_toolkits_without_connect_or_close`.

**2. Lifecycle swallows toolkit errors**
- One stuck toolkit must not block the rest of asetup/aclose. Errors
  are logged via `logger.warning` and execution continues. Tested in
  `test_lifecycle_swallows_toolkit_errors`.

**3. `active_providers()` returns a defensive copy**
- Callers that walk the snapshot must not be able to mutate the live
  `_ACTIVE_PROVIDERS` registry. Tested in
  `test_active_providers_returns_snapshot`.

### Coverage gate addition for `pyproject.toml`

Beyond the plan's explicit list (Makefile + tests.yml), I also had to
add `agents.utils.context_provider` to `[tool.coverage.run].source` in
`pyproject.toml`. Without this entry pytest-cov did not instrument the
file at all (it lived outside the configured source roots), so the
`--include` filter would have shown 0%. This is a CLAUDE.md rule 6
correctness fix, not a deviation in scope.

## Authentication Gates

None encountered. All work was implementation + tests + lint/type/coverage.

## Known Stubs

None. All migrated code is production-quality. `_StubToolkit` exists
only inside `tests/unit/test_context_provider.py`.

## Self-Check: PASSED

- File `agents/utils/context_provider.py` — FOUND.
- File `agents/instructions/ibmi-system-health-sub.md` — FOUND.
- File `tests/unit/test_context_provider.py` — FOUND.
- File `.planning/quick/260504-cpx-mcp-context-provider-for-system-health/260504-cpx-SUMMARY.md` — FOUND (this file).
- Modified `agents/system_health.py`, `agents/instructions/ibmi-system-health.md`, `app/factory.py`, `Makefile`, `.github/workflows/tests.yml`, `pyproject.toml` — all visible in `git log`.
- Commits: `b30f41d`, `cbd6e7d`, `c34f9c7`, `e45d799`, `5712ed0` — all FOUND in `git log --oneline`.
- Validation: `ruff` clean, `mypy` clean, `make test-cov` 167/167 passing at 94%, `make test-integration` 50/50 passing.
