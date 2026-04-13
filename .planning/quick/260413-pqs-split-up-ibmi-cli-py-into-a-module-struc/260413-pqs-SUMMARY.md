---
quick_id: 260413-pqs
type: execute
status: complete
completed_at: 2026-04-13
commit: 84c9b03
duration_minutes: 8
---

# Quick Task 260413-pqs: Split ibmi_cli.py into Module Package — Summary

## One-liner

Atomic file→package refactor: 1029-line `agents/tools/ibmi_cli.py` converted into `agents/tools/ibmi_cli/` with six submodules split along the existing §A–§G banner boundaries; zero logic changes, all 18 smoke tests green, ruff + mypy clean.

## Changes Made

| File | Section | Lines | Role |
| --- | --- | --- | --- |
| `agents/tools/ibmi_cli/__init__.py` | (new) | 97 | Package facade — re-exports 14 public symbols + full error-code set |
| `agents/tools/ibmi_cli/_env.py` | §A | 33 | Child-process env scrubbing (`_scrub_child_env`, `_IBMI_MCP_SERVER_ENV_VARS`) |
| `agents/tools/ibmi_cli/envelope.py` | §B | 123 | `Envelope`, `PreflightError`, 17 error-code constants, envelope factories |
| `agents/tools/ibmi_cli/sql.py` | §C | 53 | Pure SQL builders (`_escape_sql_literal`, `qcmdexc_wrap`, `pase_call_wrap`, `services_info_query`) |
| `agents/tools/ibmi_cli/preflight.py` | §D | 141 | 8 pure validators returning `PreflightError \| None` |
| `agents/tools/ibmi_cli/dispatch.py` | §E | 137 | `CommandSpec`, `_parse_cli_envelope`, `_EXIT_SUCCESS` |
| `agents/tools/ibmi_cli/toolkit.py` | §F + §G | 620 | `IBMiCLITools(Toolkit)` — `__init__`, `_dispatch`, `_log`, 13 tool wrappers |
| `agents/tools/ibmi_cli.py` | — | — | **deleted** (git detected rename → `toolkit.py` at 58% similarity) |

Total new code: 7 files, 1204 lines (was 1029 in one file — the delta is the per-submodule docstrings and explicit `__init__.py` re-exports; no logic was added).

## Section → File Mapping

- **§A** `CLI constants + child-env scrubbing` → `_env.py`
- **§B** `Envelope + error codes + factories` → `envelope.py`
- **§C** `SQL builders` → `sql.py`
- **§D** `Preflight validators` → `preflight.py`
- **§E** `CommandSpec + CLI envelope parser` → `dispatch.py`
- **§F + §G** `Toolkit class + tool wrappers` → `toolkit.py`

## Cross-Section Move

The plan flagged exactly one symbol as crossing a section boundary:

**`_EXIT_SUCCESS`** — originally at §A line 40 next to the env-scrub constants, but its only consumer is `_parse_cli_envelope` in §E. Moved into `dispatch.py` so `_env.py` stays purely about environment handling. No other symbol moved between sections.

## Public API Contract (unchanged)

All 14 symbols that `tests/tools/test_ibmi_cli.py` imports from `agents.tools.ibmi_cli` still resolve via the new `__init__.py`:

```python
from agents.tools.ibmi_cli import (
    ENVELOPE_PARSE_FAILURE,
    PREFLIGHT_AMBIGUOUS_DISCOVERY,
    PREFLIGHT_NO_DISCOVERY_SOURCE,
    PREFLIGHT_READ_ONLY_VIOLATION,
    PREFLIGHT_TOOL_NOT_IN_SCOPE,
    RUNTIME_CLI_TIMEOUT,
    CommandSpec,
    Envelope,
    IBMiCLITools,
    _escape_sql_literal,
    _scrub_child_env,
    pase_call_wrap,
    qcmdexc_wrap,
    services_info_query,
)
```

Four production consumers were verified untouched:

- `registry/__init__.py:95` — `from agents.tools.ibmi_cli import IBMiCLITools`
- `agents/agent_builder.py:16` — same
- `agents/utils/toolsets.py:70` — same
- `agents/experimental/system_health_cli.py:31` — same

## Security Invariants Preserved Byte-for-Byte

- **`_escape_sql_literal`** — exactly one definition, in `sql.py` (grep confirmed: `__init__.py` re-export only, no duplicate definition).
- **`subprocess.run`** — exactly one call site, in `toolkit.py:160` inside `_dispatch`, still with `shell=False` and `env=_scrub_child_env()`. The only other mention is a docstring reference in `dispatch.py:10`.
- **`logger.info("ibmi_cli.invoke", extra=extra)`** — exists verbatim at `toolkit.py:234` inside `_log`. Event name unchanged; operators grepping for `ibmi_cli.invoke` continue to match.

## Observable Log-Name Shift (expected)

The logger object now lives in `agents.tools.ibmi_cli.toolkit` instead of `agents.tools.ibmi_cli` because `getLogger(__name__)` sees the submodule name. The event string `"ibmi_cli.invoke"` is the stable search anchor and is unchanged — this is a technical observability shift that does not affect any log-search tooling that matches on the event name.

## Verification Gates (all green)

| Gate | Command | Result |
| --- | --- | --- |
| 1. Filesystem layout | `test -f ... && ! test -f agents/tools/ibmi_cli.py` | PASS |
| 2. Import surface | `uv run python -c "from agents.tools.ibmi_cli import (...)"` | PASS — 14 symbols |
| 3. Ruff | `uv run ruff check .` | `All checks passed!` |
| 4. Mypy | `uv run mypy . --config-file pyproject.toml` | `Success: no issues found in 106 source files` |
| 5. Pytest | `uv run pytest tests/tools/test_ibmi_cli.py -v` | `18 passed in 0.22s` |

Plus four production smoke checks (each exits 0):

- `IBMiCLITools()` — default construction (agent_builder path)
- `IBMiCLITools(toolsets=['performance'])` — scoped construction
- `IBMiCLITools().tools` includes `run_sql` — wiring check
- `agents.utils.toolsets.ibmi_cli_tools()` — toolsets factory path

## Deviations from Plan

**None.** The plan was executed exactly as written. The only minor item worth noting is that `dispatch.py` does not import `typing.Any` (the plan's suggested import list included it defensively, but `_parse_cli_envelope` uses only concrete types). Including an unused `Any` import would have failed ruff's F401 rule. This is not a deviation from plan *intent* — the plan instructed "Do not rewrite logic" and "do not suppress warnings with `# noqa`," and the absent `Any` is a transcription tightness, not a logic change.

## Auto-fixed Issues

None. No bugs, no missing functionality, no blocking issues. The refactor was pure file motion.

## Authentication Gates

None. Refactor is filesystem + type-check only.

## Known Stubs

None — every symbol the tests or production code import resolves to real code in the correct submodule.

## Threat Flags

None — refactor does not add any network endpoints, auth paths, file access patterns, or schema changes. The `list_tools` workspace-path check remains in place in `toolkit.py:_list_tools_from_file` (calls `require_workspace_path` from `preflight.py`).

## Commit

**`84c9b03`** — `refactor(quick-260413-pqs): split ibmi_cli.py into 6-submodule package`

Single atomic commit per plan constraint. Git detected `ibmi_cli.py → ibmi_cli/toolkit.py` as a rename at 58% similarity (toolkit.py contains §F + §G = roughly the bottom half of the original file).

## Self-Check: PASSED

Verified post-commit:

- `test -f agents/tools/ibmi_cli/__init__.py` — FOUND
- `test -f agents/tools/ibmi_cli/_env.py` — FOUND
- `test -f agents/tools/ibmi_cli/envelope.py` — FOUND
- `test -f agents/tools/ibmi_cli/sql.py` — FOUND
- `test -f agents/tools/ibmi_cli/preflight.py` — FOUND
- `test -f agents/tools/ibmi_cli/dispatch.py` — FOUND
- `test -f agents/tools/ibmi_cli/toolkit.py` — FOUND
- `! test -f agents/tools/ibmi_cli.py` — CONFIRMED (old file deleted)
- `git log --oneline | grep 84c9b03` — FOUND
- Post-commit `uv run ruff check .` — clean
- Post-commit `uv run pytest tests/tools/test_ibmi_cli.py` — 18 passed
