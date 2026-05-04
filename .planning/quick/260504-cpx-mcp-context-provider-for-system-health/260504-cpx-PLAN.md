---
phase: 260504-cpx
plan: 01
type: execute
wave: 1
depends_on: []
files_modified:
  - agents/utils/context_provider.py
  - agents/utils/__init__.py
  - agents/utils/toolsets.py
  - agents/system_health.py
  - agents/instructions/ibmi-system-health.md
  - tests/unit/test_context_provider.py
  - Makefile
  - .github/workflows/tests.yml
  - pyproject.toml
autonomous: true
requirements:
  - QUICK-260504-cpx
must_haves:
  truths:
    - "agno version pinned in pyproject.toml exposes `agno.context.ContextProvider` (>=2.6.x with context module shipped)"
    - "`agents/utils/context_provider.py` defines `IxoraToolsetProvider(ContextProvider)` and a public helper `as_context_provider(tools, *, id, instructions, model=None, name=None)`"
    - "`as_context_provider` accepts a single `MCPTools`/`LazyMCPTools` instance OR a list of toolkits and wraps them in one sub-agent backed by a single `query_<id>` tool"
    - "Provider's `aquery(question, run_context=None)` runs the sub-agent via `arun(question, **_run_kwargs_for_sub_agent(run_context))` and returns `Answer(text=...)`"
    - "Provider's `asetup()`/`aclose()` proxy to the wrapped MCPTools' connect/close so the FastAPI lifespan owns the MCP session task"
    - "`agents/system_health.py` builds its IBM i tools via `as_context_provider(mcp_tools([...], include_tools=CORE_SQL_TOOLS, ...), id='ibmi-health', instructions=...)` and keeps `exa_tools()` flat"
    - "system_health caller prompt no longer carries the full IBM i workflow content; that content lives in the provider's `instructions=` (sub-agent prompt)"
    - "`tests/unit/test_context_provider.py` asserts: (a) `as_context_provider` returns a `ContextProvider`, (b) `provider.get_tools()` is a single tool named `query_<id>`, (c) calling that tool routes through the sub-agent and returns the sub-agent's text in the JSON payload, (d) `mcp_auth_token` contextvar is visible inside the sub-agent's tool call (Q1 spike from research/questions.md)"
    - "`agents/utils/context_provider.py` is added to the coverage gate's `--include` list in both `Makefile` and `.github/workflows/tests.yml` (per CLAUDE.md workflow rule 6)"
    - "`uv run ruff check .` and `uv run mypy . --config-file pyproject.toml` are clean"
    - "`make test-cov` passes — tier-1 coverage gate stays at 85% on the listed source files"
    - "Manual verification: `uv run python -m agents.system_health` returns a coherent health response and the agent's tool count drops from the current ~16 to 1 (`query_ibmi_health`) plus Exa's flat tools"
  artifacts:
    - path: "agents/utils/context_provider.py"
      provides: "IxoraToolsetProvider + as_context_provider helper"
      contains: "class IxoraToolsetProvider"
    - path: "agents/utils/context_provider.py"
      provides: "Public helper export"
      contains: "def as_context_provider"
    - path: "agents/system_health.py"
      provides: "First agent migrated to wrapped surface"
      contains: "as_context_provider"
    - path: "tests/unit/test_context_provider.py"
      provides: "Tier-1 unit tests for provider wrapping + contextvar propagation"
      contains: "mcp_auth_token"
    - path: "Makefile"
      provides: "Coverage gate updated to include new module"
      contains: "agents/utils/context_provider.py"
  key_links:
    - from: "agents/utils/context_provider.py"
      to: "agno.context.ContextProvider"
      via: "subclass"
      pattern: "class IxoraToolsetProvider\\(ContextProvider\\)"
    - from: "agents/system_health.py"
      to: "agents/utils/context_provider.py"
      via: "import + call"
      pattern: "as_context_provider\\("
    - from: "agents/utils/context_provider.py"
      to: "agents/utils/toolsets.py"
      via: "design boundary — toolsets.py keeps building MCPTools, context_provider.py wraps them"
      pattern: "MCPTools"
---

<objective>
Build `as_context_provider()` — a generic, opt-in wrapper that turns any
toolkit (or list of toolkits) into a single `query_<id>(question)` tool
backed by an internal sub-agent. Migrate `agents/system_health.py` as the
single pilot. Confirm both local (`MCP_AUTH_MODE != "ibmi"`) and Railway
(`LazyMCPTools` + contextvar auth) paths work. Do not migrate other
agents — that is `seeds/context-providers-scale-to-all-agents.md`.

Output:
- `agents/utils/context_provider.py` — `IxoraToolsetProvider` (subclass of
  `agno.context.ContextProvider`) plus the public `as_context_provider(
  tools, *, id, instructions, model=None, name=None)` helper.
- `agents/system_health.py` — wired through `as_context_provider`, with
  the IBM i workflow body relocated into the provider's
  `instructions=` (sub-agent prompt). `exa_tools()` stays flat.
- `agents/instructions/ibmi-system-health.md` — split: caller stub stays
  in the file (or shrinks to shared-block pointers); sub-agent body
  becomes the provider's instruction text (loaded from a sibling file
  or inlined — your call as long as it's clean).
- `tests/unit/test_context_provider.py` — tier-1 unit tests covering
  the provider shape, the wrapped-tool surface, sub-agent invocation,
  and the `mcp_auth_token` contextvar propagation spike (Q1).
- `Makefile` + `.github/workflows/tests.yml` — coverage gate updated
  per CLAUDE.md workflow rule 6.
</objective>

## Tasks

### Task 1 — Verify agno version exposes `ContextProvider`

- Read pinned version in `pyproject.toml` (currently `agno>=2.6.1`).
- Confirm `from agno.context import ContextProvider, ContextMode, Answer, Status`
  works in the docker image used by `make test-unit`. If the released
  agno on PyPI does not yet ship `agno.context.*`:
  - Bump the pin to the first release that does, OR
  - Pin to the local agno-dev clone temporarily (only if no release
    exists yet — preferred is to wait for a release).
- Update `requirements.txt` and `uv.lock` via `./scripts/generate_requirements.sh`
  + `uv lock` if a bump was needed.

**Verify:** `uv run python -c "from agno.context import ContextProvider; print('ok')"`
prints `ok`.

### Task 2 — Build `IxoraToolsetProvider` and `as_context_provider`

Create `agents/utils/context_provider.py`. The subclass owns:

- `__init__(self, *, id, instructions, tools, model=None, name=None)` —
  stores the toolkits list, model (default None → caller's choice or a
  configured Haiku via `get_model(model_id=DEFAULT_TEAM_MODEL_ID)`),
  and the sub-agent prompt text. Calls `super().__init__(id=id, name=name or id, mode=ContextMode.default, model=model, read=True, write=False)`.
- `_default_tools()` returns `[self._query_tool()]` (single `query_<id>` tool).
- `_aensure_agent()` lazily builds the sub-agent the first time `aquery`
  is called: `Agent(id=f"{self.id}-sub", name=self.name, model=self.model,
  instructions=self.instructions_text, tools=self.toolkits, markdown=True)`.
  Cache on `self._agent`.
- `aquery(question, *, run_context=None) -> Answer` — calls
  `await self._aensure_agent().arun(question, **self._run_kwargs_for_sub_agent(run_context))`
  then `return answer_from_run(run)` (mirroring agno's pattern;
  `answer_from_run` lives in `agno.context._utils`). If that helper is
  not public, inline its 5-line equivalent: `Answer(text=str(run.content) if getattr(run, "content", None) else None)`.
- `query()` — raise `NotImplementedError` ("use aquery; sub-agent runs are async").
- `astatus()`/`status()` — return `Status(ok=True, detail=f"{N} toolkit(s) wrapped")`.
  No live MCP probe — that's `mcp_tools()`'s job.
- `asetup()` / `aclose()` — for each toolkit in `self.toolkits` that has
  an async `connect()`/`close()` method, await it. For `LazyMCPTools` and
  `MCPTools` this means: at app boot the local-mode `MCPTools.connect()`
  fires once; for `LazyMCPTools` it's a no-op (no auth headers yet).

Public helper:

```python
def as_context_provider(
    tools: ToolType | list[ToolType],
    *,
    id: str,
    instructions: str,
    model: Model | None = None,
    name: str | None = None,
) -> IxoraToolsetProvider:
    """Wrap one or more toolkits behind a single `query_<id>(question)` tool."""
    toolkits = list(tools) if isinstance(tools, list) else [tools]
    return IxoraToolsetProvider(id=id, instructions=instructions, tools=toolkits,
                                model=model, name=name)
```

**Verify:** `uv run python -c "from agents.utils.context_provider import as_context_provider; print(as_context_provider.__doc__)"` runs.

### Task 3 — Migrate `agents/system_health.py`

- Build the IBM i toolkit bundle as today via `mcp_tools([...], include_tools=..., requires_confirmation_tools=...)` BUT pass it into `as_context_provider`.
- Load the **sub-agent** instructions from a new file
  `agents/instructions/ibmi-system-health-sub.md` (or inline if simpler) — this
  carries the `## Mission`, `## Workflow`, SQL policy, domain rules currently
  in `agents/instructions/ibmi-system-health.md`.
- Shrink the **caller** instructions: `GUARDRAILS` + `FORMATTING` shared
  blocks + a one-line pointer "for IBM i performance and health questions,
  call `query_ibmi_health(question)`" + the provider's `instructions()`
  string appended.
- The agent's `tools=` becomes:
  ```python
  tools = collect_tools(
      *as_context_provider(
          mcp_tools([...], include_tools=CORE_SQL_TOOLS, requires_confirmation_tools=SQL_CONFIRMATION_TOOLS),
          id="ibmi-health",
          instructions=SUB_AGENT_INSTRUCTIONS,
          model=get_model(model_id=DEFAULT_TEAM_MODEL_ID),
      ).get_tools(),
      exa_tools(),
  )
  ```
- Keep `system_health_team_member = system_health_agent.deep_copy(...)`. Verify Q3 (deep_copy share-vs-clone behaviour) — if the deep_copy clones the provider (independent sub-agent), document it; if it shares, audit the local-vs-Railway implication and note in SUMMARY.md.

**Verify:** `uv run python -m agents.system_health` runs end-to-end against a
local docker stack; response is coherent; `agent.tools` has length 2 (one
`query_ibmi_health` plus `exa_tools` toolkit).

### Task 4 — Wire `asetup`/`aclose` into the AgentOS lifespan

Find where `app/factory.py` (or `app/main.py`) constructs the AgentOS / FastAPI
app. After all agents are built, walk every agent's tools, find any
`IxoraToolsetProvider`-owned tool's parent provider, and add `provider.asetup()`
to the lifespan startup and `provider.aclose()` to shutdown. Use
`asyncio.gather(*..., return_exceptions=True)` for both phases (one stuck
provider must not block the others). Idempotent: providers that fail
asetup log a warning and the app keeps starting.

**Implementation note:** `agno.context.ContextProvider.get_tools()` returns
a list of tool callables, not the provider object. The cleanest path is to
keep a module-level registry inside `agents/utils/context_provider.py`:
`_ACTIVE_PROVIDERS: list[IxoraToolsetProvider] = []` populated by
`as_context_provider(...)`. The lifespan walks that list. Document
limitations (registry is process-global; fine for the pilot).

**Verify:** Add a startup log line "MCP context providers ready: N" and
confirm it appears once in `docker compose logs agentos-api` after a
clean restart.

### Task 5 — Tier-1 unit tests

Create `tests/unit/test_context_provider.py`:

1. `test_as_context_provider_returns_provider_with_single_tool` — wrap a
   stub toolkit; assert `provider.get_tools()` has length 1 and the tool's
   name is `query_<id>` (sanitized).
2. `test_aquery_routes_through_subagent_and_returns_text` — wrap a stub
   toolkit whose only tool returns "stub-answered: {question}"; call
   `await provider.aquery("ping")`; assert the returned `Answer.text`
   contains "ping" or the stub output. Use a fake `Model` (or mock
   `Agent.arun`) to avoid hitting a real provider.
3. `test_mcp_auth_token_contextvar_propagates_into_subagent` — Q1 spike.
   Build a stub toolkit whose `connect()` records `mcp_auth_token.get(None)`.
   Set the contextvar via `mcp_auth_token.set("test-token-xyz")` in the
   test, call `await provider.aquery("ping")`, assert the recorded value
   is `"test-token-xyz"`. If this fails, the pattern needs explicit
   contextvar copy in `aquery` — fold the fix into the implementation.
4. `test_query_raises_not_implemented` — sync `query()` should raise.
5. `test_invalid_id_sanitization` — pass `id="ibmi health!"`; tool name
   should be `query_ibmi_health`.

**Verify:** `make test-unit` passes; all five tests run.

### Task 6 — Coverage gate update

Per CLAUDE.md workflow rule 6: add `agents/utils/context_provider.py` to
the `--include` list in:
- `Makefile` (target `test-cov`)
- `.github/workflows/tests.yml` (the `unit-and-http` job's coverage step)

**Verify:** `make test-cov` reports the new file in the coverage table and
the 85% gate still passes.

### Task 7 — Validation gate (per CLAUDE.md workflow rule 1)

Run in order:
1. `uv run ruff check .`
2. `uv run mypy . --config-file pyproject.toml`
3. `make test-cov`

If any fails, fix root cause — do not skip or `# noqa` past it.

### Task 8 — Manual verification + measurement

After lifespan wiring is in:
1. `docker compose restart agentos-api` (workflow rule 2)
2. Drive a representative system_health prompt through the API
   (e.g. `agno-cli` or a curl call to `/agents/ibmi-system-health/runs`):
   "Give me a full system health check — CPU, memory, and top jobs."
3. Confirm the response is coherent and uses the IBM i MCP tools
   (visible in traces).
4. **Measure (Q2):** record wall-clock latency, total tokens, and
   total cost from the trace. Compare to a `git stash`'d flat-mode run.
   Capture numbers in the phase SUMMARY.md.
5. Confirm the caller agent's prompt context shows 1 `query_ibmi_health`
   tool schema (plus Exa) — not the previous ~16.

## Out of Scope

- Migrating any other agent (text2sql, security, work_management, etc.).
- Wrapping `exa_tools()` in a provider — left flat to demonstrate
  mix-and-match; revisit during scale-out.
- Custom MCP server registration UX changes — the helper already accepts
  any `MCPTools`-shaped object.
- Team coordinator changes. The team_member deep_copy is included only
  because it's part of system_health.py; deeper team integration is
  scale-out work.
- Replacing `tools/*.yaml → toolsets.json`. Pipeline stays.

## Risks & Mitigations

- **agno released version may not ship `agno.context.*`** — mitigation in
  Task 1; bump or wait. Do not vendor agno code.
- **`Agent.deep_copy` semantics on the provider's sub-agent** (Q3) —
  mitigation: read agno source, write the assertion test, document
  behaviour in SUMMARY.md. If shared, ensure it's safe in local mode
  (it is — single connection); flag for Railway scale-out.
- **anyio cancel-scope errors at shutdown** — mitigation: lifespan
  ownership pattern from agno cookbook `06_mcp_server.py`; `aclose`
  on the same task that called `asetup`.
- **Per-request contextvar propagation broken** (Q1) — caught by the
  tier-1 spike test in Task 5.3. If broken, fix before shipping;
  options include explicit `copy_context()` wrapping in `aquery` or
  passing the token via `metadata` in `_run_kwargs_for_sub_agent`.

## Done When

All `must_haves.truths` are satisfied; CLAUDE.md workflow rules 1, 2, 6
are observed; manual measurement numbers are captured in
`260504-cpx-SUMMARY.md`.
