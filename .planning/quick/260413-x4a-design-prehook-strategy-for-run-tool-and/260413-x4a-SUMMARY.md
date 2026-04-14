---
quick_id: 260413-x4a
description: design prehook strategy for run_tool and add describe_tool to ibmi cli toolkit
date: 2026-04-14
status: complete
commits:
  - 90c406c feat(quick-260413-x4a) add describe_tool primitive + PREFLIGHT_SCHEMA_NOT_DISCLOSED
  - 03f5ec9 feat(quick-260413-x4a) enforce list→describe→run gate via run_tool pre_hook
  - 3c6de56 chore merge quick task worktree (260413-x4a)
---

# Quick Task 260413-x4a — Summary

## Goal

Add a progressive disclosure contract to the experimental IBM i CLI toolkit so agents
must call `describe_tool(name)` before `run_tool(name, ...)` — making the LLM see
parameter schemas, defaults, and descriptions before executing tools.

## What shipped

### Task 1 — `describe_tool` primitive + new error code

- **`agents/tools/ibmi_cli/envelope.py`** — added `PREFLIGHT_SCHEMA_NOT_DISCLOSED`
  error code constant.
- **`agents/tools/ibmi_cli/__init__.py`** — re-exported the new constant.
- **`agents/tools/ibmi_cli/toolkit.py`** — added
  `IBMiCLITools.describe_tool(tool_name, run_context=None)`. Method:
  - Applies the existing `require_toolset_scope` preflight when the toolkit is scoped.
  - Dispatches `CommandSpec(argv=("tools", "show", tool_name), use_tools_path=True)`
    via the existing `_dispatch()` path — no new subprocess code, no YAML parsing.
    Returns the CLI envelope unchanged, merged with ixora metadata.
  - Side effect: on successful dispatch, adds `tool_name` to
    `run_context.session_state["ibmi_described"]` as a mutable set. Guard-clauses
    handle missing/None `run_context`, None `session_state`, and existing wrong-type
    values without raising.
  - Exposed in `exposed_tools` between `run_tool` and `run_cl`. Not added to
    `confirmation_tools` (describe is read-only schema introspection).

### Task 2 — Agno `pre_hook` gate wiring `list → describe → run`

- **`agents/tools/ibmi_cli/toolkit.py`** — added module-level function
  `_require_schema_disclosed(fc, run_context)`. Uses `fc.arguments.get("tool_name")`,
  `run_context.session_state["ibmi_described"]`, raises `AgentRunException` with
  the `PREFLIGHT_SCHEMA_NOT_DISCLOSED` prefix whenever:
  - `tool_name` is missing or not a string (defensive).
  - `session_state` is missing or not a dict.
  - The described set is missing, wrong type, or doesn't contain `tool_name`.
- Hook attachment happens in `IBMiCLITools.__init__` after `super().__init__()`:
  `self.functions.get("run_tool")` → `fn.pre_hook = _require_schema_disclosed`.
  None-safe. Only `run_tool` is gated; `describe_tool` is never hooked.
- **`run_tool` docstring updated** — leads with the required workflow so
  Agno's `get_entrypoint_docstring()` surfaces the rule to the LLM every turn
  via the tool's `Function.description`.
- **`describe_tool` docstring** — mirrors the contract and documents the
  return-envelope shape (`{name, description, source, toolsets, readOnly,
  parameters, sql}`).

## Tests added (11 new, 30 total — all pass)

**§H  describe_tool — schema disclosure primitive** (5 tests)
- `test_describe_tool_error_code_is_importable`
- `test_describe_tool_dispatches_tools_show_argv` — argv assembly + envelope passthrough
- `test_describe_tool_scope_failure_envelope` — scoped rejection
- `test_describe_tool_in_scope_passes_guard` — scoped pass-through
- `test_describe_tool_records_session_state` — in-place mutation side effect

**§I  run_tool pre-hook gate** (6 tests)
- `test_pre_hook_blocks_undisclosed_run_tool`
- `test_pre_hook_allows_disclosed_run_tool`
- `test_pre_hook_blocks_when_session_state_missing` (both `None` ctx and `None` state)
- `test_pre_hook_blocks_when_tool_name_missing` (defensive malformed-arg path)
- `test_run_tool_function_carries_pre_hook` — init wires the hook
- `test_describe_tool_function_has_no_pre_hook` — describe is never gated

## Validation

| Check | Result |
|---|---|
| `uv run ruff check .` | all passed |
| `uv run ruff format --check .` | 171 files already formatted |
| `uv run mypy agents/tools/ibmi_cli/ tests/tools/test_ibmi_cli.py --config-file pyproject.toml` | success, 8 files clean |
| `uv run pytest tests/tools/test_ibmi_cli.py -q` | 30 passed in 0.19s |
| Project-wide mypy (106 files) | success, no issues |

## Design fidelity notes

All 5 locked design decisions preserved:

1. `describe_tool` is a new method — **not** folded into `list_tools` or `run_tool`.
2. Dispatches via `_dispatch(CommandSpec(...))` using the existing envelope path.
3. Pre-hook is a **module-level function** (not a method), attached post-
   `super().__init__()` via `self.functions.get("run_tool").pre_hook = ...`.
4. `run_tool` body is byte-unchanged — the gate is a new **pre-entry layer**.
5. Scope guard applies to `describe_tool` too, using the same
   `require_toolset_scope` validator as `run_tool`.

Additionally: `list_tools` is unchanged (skinny name-only output preserved);
production MCP agents are untouched; `_scrub_child_env`, SQL builders, error
taxonomy, and `_dispatch` internals are all untouched.

## Merge resolution note

The quick task was executed in an isolated worktree while the main branch had
an independent pending fix (`36fe889 fix(ibmi_cli): resolve run_tool "Available
tools: (none)"`). The merge from the worktree produced conflicts in
`tests/tools/test_ibmi_cli.py` where both changes appended code at the same
location. Resolved by unioning: main-branch regression test
`test_run_tool_dispatch_includes_project_tools_path` kept intact, worktree's
`§H` + `§I` test sections appended after it. Final test count: 30 passing.
The regression test's docstring was amended to note that it predates the
pre-hook gate and is bypassed by a direct-method call (not an Agno Function
call path), so the gate never fires against it.
