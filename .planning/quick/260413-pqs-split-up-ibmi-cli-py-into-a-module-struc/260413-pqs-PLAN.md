---
quick_id: 260413-pqs
type: execute
wave: 1
depends_on: []
files_modified:
  - agents/tools/ibmi_cli.py        # deleted
  - agents/tools/ibmi_cli/__init__.py       # new — public re-exports
  - agents/tools/ibmi_cli/_env.py           # new — §A
  - agents/tools/ibmi_cli/envelope.py       # new — §B
  - agents/tools/ibmi_cli/sql.py            # new — §C
  - agents/tools/ibmi_cli/preflight.py      # new — §D
  - agents/tools/ibmi_cli/dispatch.py       # new — §E
  - agents/tools/ibmi_cli/toolkit.py        # new — §F + §G
autonomous: true
must_haves:
  truths:
    - "`from agents.tools.ibmi_cli import IBMiCLITools` still works unchanged"
    - "All 14 symbols imported by tests/tools/test_ibmi_cli.py still resolve from the package root"
    - "All 18 existing tests in tests/tools/test_ibmi_cli.py pass unchanged"
    - "`uv run ruff check .` is clean"
    - "`uv run mypy . --config-file pyproject.toml` is clean"
    - "Each new submodule has a single concern — env / envelope / sql / preflight / dispatch / toolkit"
    - "No clever indirection: code is moved, not rewritten; no new abstractions"
    - "Security story preserved: one `_escape_sql_literal`, no `shell=True`, env scrub intact, structured log call intact"
  artifacts:
    - path: "agents/tools/ibmi_cli/__init__.py"
      provides: "Public package surface — re-exports every symbol external callers + tests touch"
      contains: "IBMiCLITools, Envelope, CommandSpec, PreflightError, error codes, SQL builders, _scrub_child_env"
    - path: "agents/tools/ibmi_cli/_env.py"
      provides: "§A environment scrubbing — isolates the MCP→CLI env-leak fix"
      contains: "_IBMI_MCP_SERVER_ENV_VARS, _scrub_child_env"
    - path: "agents/tools/ibmi_cli/envelope.py"
      provides: "§B Envelope dict subclass, PreflightError dataclass, error code constants, envelope factories"
      contains: "Envelope, PreflightError, _error_envelope, _python_success_envelope, PREFLIGHT_*, RUNTIME_*, ENVELOPE_*"
    - path: "agents/tools/ibmi_cli/sql.py"
      provides: "§C pure SQL builders — the single home of SQL-literal escaping"
      contains: "_escape_sql_literal, qcmdexc_wrap, pase_call_wrap, services_info_query"
    - path: "agents/tools/ibmi_cli/preflight.py"
      provides: "§D pure validators returning PreflightError|None"
      contains: "_is_inquiry_cl, require_toolset_scope, require_inquiry_verb, require_pase_enabled, require_length_bounds, require_absolute_path, require_workspace_path, parse_tool_parameters, _CL_INQUIRY_PREFIXES"
    - path: "agents/tools/ibmi_cli/dispatch.py"
      provides: "§E CommandSpec + CLI envelope parser (pure, subprocess-free)"
      contains: "CommandSpec, _parse_cli_envelope, _EXIT_SUCCESS"
    - path: "agents/tools/ibmi_cli/toolkit.py"
      provides: "§F + §G IBMiCLITools Agno Toolkit class — __init__, _dispatch, _log, and all tool wrappers"
      contains: "class IBMiCLITools(Toolkit)"
  key_links:
    - from: "agents/tools/ibmi_cli/__init__.py"
      to: "all six submodules"
      via: "from .{module} import {symbols}"
      pattern: "from \\._env import|from \\.envelope import|from \\.sql import|from \\.preflight import|from \\.dispatch import|from \\.toolkit import"
    - from: "agents/tools/ibmi_cli/toolkit.py"
      to: "envelope / sql / preflight / dispatch / _env"
      via: "relative imports"
      pattern: "from \\.(envelope|sql|preflight|dispatch|_env) import"
    - from: "tests/tools/test_ibmi_cli.py"
      to: "agents/tools/ibmi_cli (package)"
      via: "top-level package import — unchanged, proves re-exports work"
      pattern: "from agents\\.tools\\.ibmi_cli import"
    - from: "registry/__init__.py / agents/agent_builder.py / agents/experimental/system_health_cli.py / agents/utils/toolsets.py"
      to: "agents.tools.ibmi_cli.IBMiCLITools"
      via: "unchanged top-level import"
      pattern: "from agents\\.tools\\.ibmi_cli import IBMiCLITools"
---

<objective>
Convert `agents/tools/ibmi_cli.py` (1029-line module) into a Python package at
`agents/tools/ibmi_cli/` with one concern per submodule, using the existing
§A–§G banner-commented sections as the split boundaries.

Purpose: The file is currently unnavigable at 1029 lines. Its internal sections
are already natural module boundaries. Splitting them into submodules makes the
code easier to read, review, and extend. The refactor is pure motion —
zero logic changes, zero API changes, zero test changes.

Output: Six new files under `agents/tools/ibmi_cli/` + an `__init__.py` that
re-exports every symbol the existing tests and production consumers import.
The old `agents/tools/ibmi_cli.py` is deleted. All 18 existing smoke tests
still pass. Ruff and mypy still pass. The four production import sites are
untouched.
</objective>

<execution_context>
@$HOME/.claude/get-shit-done/workflows/execute-plan.md
@$HOME/.claude/get-shit-done/templates/summary.md
</execution_context>

<context>
@CLAUDE.md
@agents/tools/ibmi_cli.py
@tests/tools/test_ibmi_cli.py
@agents/utils/toolsets.py
@agents/agent_builder.py
@agents/experimental/system_health_cli.py
@registry/__init__.py
@pyproject.toml

<interfaces>
<!-- Exact symbol list the new __init__.py MUST re-export. Extracted from -->
<!-- grep of tests/tools/test_ibmi_cli.py + production consumers. -->
<!-- Do not guess — this list is the contract. -->

From tests/tools/test_ibmi_cli.py lines 18-33 (every symbol below MUST
be importable as `from agents.tools.ibmi_cli import <name>`):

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

From production consumers (4 sites, all top-level):
- `registry/__init__.py:95` — `from agents.tools.ibmi_cli import IBMiCLITools`
- `agents/agent_builder.py:16` — `from agents.tools.ibmi_cli import IBMiCLITools`
- `agents/utils/toolsets.py:70` — `from agents.tools.ibmi_cli import IBMiCLITools`
- `agents/experimental/system_health_cli.py:31` — `from agents.tools.ibmi_cli import IBMiCLITools`

Full inventory of symbols in the current file (must survive the split,
distributed across the new submodules — see `files_modified`):

```text
§A (_env.py):
  _EXIT_SUCCESS                      # int constant (MOVED to dispatch.py — see note)
  _IBMI_MCP_SERVER_ENV_VARS          # frozenset[str]
  _scrub_child_env() -> dict[str,str]

§B (envelope.py):
  # Error code constants
  PREFLIGHT_TOOL_NOT_IN_SCOPE
  PREFLIGHT_INVALID_JSON
  PREFLIGHT_READ_ONLY_VIOLATION
  PREFLIGHT_PASE_DISABLED
  PREFLIGHT_PASE_RELATIVE_PATH
  PREFLIGHT_PASE_LENGTH
  PREFLIGHT_PATH_OUTSIDE_WORKSPACE
  PREFLIGHT_NO_DISCOVERY_SOURCE
  PREFLIGHT_AMBIGUOUS_DISCOVERY
  PREFLIGHT_UNKNOWN_TOOLSET
  PREFLIGHT_FILE_NOT_FOUND
  PREFLIGHT_INVALID_YAML
  RUNTIME_CLI_NOT_FOUND
  RUNTIME_CLI_TIMEOUT
  RUNTIME_EXIT_CODE
  ENVELOPE_PARSE_FAILURE
  ENVELOPE_MISSING_OK
  # Types + factories
  class Envelope(dict)
  _error_envelope(command, code, message, *, source, elapsed_ms, details) -> Envelope
  _python_success_envelope(command, data, *, rows, elapsed_ms) -> Envelope
  @dataclass class PreflightError

§C (sql.py):
  _escape_sql_literal(value: str) -> str
  qcmdexc_wrap(command: str) -> str
  pase_call_wrap(pase_command: str) -> str
  services_info_query(filter_pattern: str | None) -> str

§D (preflight.py):
  _CL_INQUIRY_PREFIXES                 # tuple[str, ...]
  _is_inquiry_cl(command: str) -> bool
  require_toolset_scope(...)
  require_inquiry_verb(...)
  require_pase_enabled(...)
  require_length_bounds(...)
  require_absolute_path(...)
  require_workspace_path(...)
  parse_tool_parameters(...)

§E (dispatch.py):
  _EXIT_SUCCESS                        # moved from §A; used only by _parse_cli_envelope
  @dataclass class CommandSpec
  _parse_cli_envelope(stdout, stderr, returncode, tool_name, elapsed_ms) -> tuple[Envelope, str|None]

§F + §G (toolkit.py):
  class IBMiCLITools(Toolkit)
    __init__(...)
    _resolve_tools_path() -> str | None
    _dispatch(spec: CommandSpec) -> Envelope
    _log(...) -> None
    run_sql, run_tool, list_schemas, list_tables, list_columns,
    describe, validate_sql, run_cl, run_pase, discover_services,
    list_tools, _list_tools_from_file, _list_tools_from_scope
```

Note on `_EXIT_SUCCESS`: In the old file it sits in §A next to the env
scrub constants, but it is a dispatch-local sentinel used only inside
`_parse_cli_envelope` (to decide whether an empty-stdout success is
reasonable). Move it to `dispatch.py` with its only consumer so
`_env.py` stays purely about environment handling. This is the ONLY
symbol that crosses a section boundary in the split.
</interfaces>

<facts_you_must_not_forget>
1. Python cannot have both `agents/tools/ibmi_cli.py` AND `agents/tools/ibmi_cli/`
   coexisting. This refactor must land atomically — creating the package
   directory requires deleting the old `.py` file in the same commit.

2. `tests/tools/test_ibmi_cli.py` is 360 lines and uses exactly 14 imports from
   the package top level. These 14 imports are the hard contract. If any is
   missing from the new `__init__.py`, pytest collection fails with ImportError
   and all 18 tests "fail" before they run.

3. `pyproject.toml` line 53 already ships a glob: `include = ["app*", "agents*", ...]`.
   No pyproject changes are needed — setuptools will pick up the new
   `agents.tools.ibmi_cli` subpackage automatically.

4. The test file uses the string literal `"RUNTIME_CLI_NOT_FOUND"` at line 310
   (it reads the code off the envelope, not via import). The constant still
   needs to exist in `envelope.py` because `_dispatch` references it directly.
   But the test itself does not import it — so re-exporting it is defensive,
   not strictly required. Re-export it anyway for consistency with the other
   RUNTIME_* / PREFLIGHT_* / ENVELOPE_* codes.

5. Ruff's `__init__.py` rule is already relaxed in pyproject.toml:
   `"__init__.py" = ["F401", "F403"]` (line 60). This means re-exports in the
   new `__init__.py` will NOT trigger unused-import warnings. No `__all__`
   is strictly required, but add one anyway for explicit intent.

6. The module-level docstring on the current file (lines 1-12) describes the
   whole package — move it verbatim to the new `__init__.py`. Each submodule
   gets its own short docstring describing just its section.

7. Logging: `logger = logging.getLogger(__name__)` currently produces
   `agents.tools.ibmi_cli`. After the split, the logger lives in whichever
   submodule owns `_log` (i.e. `toolkit.py`), which will produce
   `agents.tools.ibmi_cli.toolkit`. This is a log-name change that operators
   grepping for `ibmi_cli.invoke` will still find (the event name is unchanged),
   but is technically observable. Acceptable and expected — document it in the
   review but do not try to preserve the old name.

8. The existing `_log` call site uses `logger.info("ibmi_cli.invoke", extra=...)`
   with the string literal `"ibmi_cli.invoke"`. That event name is a log-search
   anchor and MUST survive unchanged.
</facts_you_must_not_forget>
</context>

<tasks>

<task type="auto">
  <name>Task 1: Convert agents/tools/ibmi_cli.py into a 6-submodule package</name>
  <files>
    agents/tools/ibmi_cli.py           (DELETE)
    agents/tools/ibmi_cli/__init__.py  (NEW)
    agents/tools/ibmi_cli/_env.py      (NEW)
    agents/tools/ibmi_cli/envelope.py  (NEW)
    agents/tools/ibmi_cli/sql.py       (NEW)
    agents/tools/ibmi_cli/preflight.py (NEW)
    agents/tools/ibmi_cli/dispatch.py  (NEW)
    agents/tools/ibmi_cli/toolkit.py   (NEW)
  </files>
  <action>
Atomic package conversion. Do all eight file operations in one pass — this
MUST land as a single coherent state because Python cannot have `ibmi_cli.py`
and `ibmi_cli/` coexisting.

### Step 1 — Create the directory

Use the Bash tool:
`mkdir -p agents/tools/ibmi_cli`

### Step 2 — Write `agents/tools/ibmi_cli/_env.py`

Copy lines 36-65 of the OLD `agents/tools/ibmi_cli.py` (§A minus `_EXIT_SUCCESS`).
Target content:

```python
"""CLI child-process environment scrubbing.

MCP-server-only env vars leak into the ``ibmi`` CLI from the shared
``.env`` and crash startup when the CLI tries to read key paths that
only exist for the MCP server. Stripping them forces the CLI to fall
back to ``~/.ibmi/config.yaml``.
"""

from __future__ import annotations

import os

_IBMI_MCP_SERVER_ENV_VARS = frozenset(
    {
        "IBMI_HTTP_AUTH_ENABLED",
        "IBMI_AUTH_PRIVATE_KEY_PATH",
        "IBMI_AUTH_PUBLIC_KEY_PATH",
        "IBMI_AUTH_KEY_ID",
        "IBMI_AUTH_ALLOW_HTTP",
        "IBMI_AUTH_TOKEN_EXPIRY_SECONDS",
        "IBMI_AUTH_MAX_CONCURRENT_SESSIONS",
        "MCP_AUTH_MODE",
    }
)


def _scrub_child_env() -> dict[str, str]:
    """Copy of ``os.environ`` with MCP-server-only vars removed."""
    return {
        k: v
        for k, v in os.environ.items()
        if k not in _IBMI_MCP_SERVER_ENV_VARS
    }
```

Note: `_EXIT_SUCCESS` does NOT go here — it moves to `dispatch.py` with its
only consumer.

### Step 3 — Write `agents/tools/ibmi_cli/envelope.py`

Copy §B from the OLD file (lines 68-178). Move verbatim:
- All 17 error code constants (`PREFLIGHT_*` x12, `RUNTIME_*` x3, `ENVELOPE_*` x2)
- `class Envelope(dict)` with its `__str__` and `__slots__`
- `_error_envelope(...)` function
- `_python_success_envelope(...)` function
- `@dataclass(frozen=True) class PreflightError` with its `to_envelope` method

Imports needed at top:
```python
from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
```

Module docstring:
```python
"""Envelope types, error codes, and failure-envelope factories.

Every tool returns an :class:`Envelope` — a ``dict[str, Any]`` subclass
whose ``__str__`` emits canonical JSON at the Agno wire boundary.
Every failure path produces the same nested shape:
``{ok: False, command, error: {code, message, details?}, ixora}``.
``ixora.source`` is one of ``"preflight"``, ``"cli"``, ``"runtime"``, or ``"python"``.
"""
```

Keep the existing inline comment about Python-synthesized vs CLI-origin
error codes (§B header block) — move it into the envelope.py body.

### Step 4 — Write `agents/tools/ibmi_cli/sql.py`

Copy §C from the OLD file (lines 181-227). Move verbatim:
- `_escape_sql_literal`
- `qcmdexc_wrap`
- `pase_call_wrap`
- `services_info_query`

Imports needed:
```python
from __future__ import annotations
```

Module docstring:
```python
"""Pure SQL builder functions for the IBM i CLI toolkit.

SECURITY: ``_escape_sql_literal`` is the single sanctioned escape
(Db2 rule — double single quotes). F-string interpolation into SQL
is prohibited in this codebase; every caller here builds SQL by
concatenation after escaping.
"""
```

### Step 5 — Write `agents/tools/ibmi_cli/preflight.py`

Copy §D from the OLD file (lines 230-350). Move verbatim:
- `_CL_INQUIRY_PREFIXES` tuple
- `_is_inquiry_cl`
- `require_toolset_scope`
- `require_inquiry_verb`
- `require_pase_enabled`
- `require_length_bounds`
- `require_absolute_path`
- `require_workspace_path`
- `parse_tool_parameters`

Imports needed:
```python
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .envelope import (
    PREFLIGHT_INVALID_JSON,
    PREFLIGHT_PASE_DISABLED,
    PREFLIGHT_PASE_LENGTH,
    PREFLIGHT_PASE_RELATIVE_PATH,
    PREFLIGHT_PATH_OUTSIDE_WORKSPACE,
    PREFLIGHT_READ_ONLY_VIOLATION,
    PREFLIGHT_TOOL_NOT_IN_SCOPE,
    PreflightError,
)
```

Module docstring:
```python
"""Preflight validators — pure functions returning ``PreflightError | None``.

Each ``require_*`` function checks one invariant without touching a
subprocess. The call site converts a non-None return into an
:class:`Envelope` via :meth:`PreflightError.to_envelope`.
"""
```

### Step 6 — Write `agents/tools/ibmi_cli/dispatch.py`

Copy §E from the OLD file (lines 353-464) PLUS `_EXIT_SUCCESS` from §A line 40.
Move verbatim:
- `_EXIT_SUCCESS = 0` (relocated from §A)
- `@dataclass(frozen=True) class CommandSpec`
- `_parse_cli_envelope` function

Imports needed:
```python
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from .envelope import (
    ENVELOPE_MISSING_OK,
    ENVELOPE_PARSE_FAILURE,
    RUNTIME_EXIT_CODE,
    Envelope,
    _error_envelope,
)
```

Module docstring:
```python
"""CLI invocation contract + envelope parser.

:class:`CommandSpec` captures the invariants of one ``ibmi`` CLI call
(tool name, argv, whether the ``--tools`` flag is needed).
:func:`_parse_cli_envelope` turns raw stdout/stderr/returncode into
an :class:`Envelope`, trusting the CLI's own ``ok`` field when present
and synthesizing a runtime/envelope error only when the CLI produced
nothing parseable.

The ``subprocess.run`` call itself lives on the Toolkit class
(:meth:`IBMiCLITools._dispatch`) because it needs instance state like
``self.system`` and ``self._resolve_tools_path()``.
"""
```

### Step 7 — Write `agents/tools/ibmi_cli/toolkit.py`

Copy §F + §G from the OLD file (lines 467-1029). Move verbatim:
- `class IBMiCLITools(Toolkit)` with its full body:
  - `__init__`
  - `_resolve_tools_path`
  - `_dispatch` (using the relocated `_parse_cli_envelope` import)
  - `_log`
  - `run_sql`, `run_tool`, `list_schemas`, `list_tables`, `list_columns`
  - `describe`, `validate_sql`, `run_cl`, `run_pase`, `discover_services`
  - `list_tools`, `_list_tools_from_file`, `_list_tools_from_scope`

Imports needed at top:
```python
"""IBMiCLITools — Agno Toolkit for the ``ibmi`` CLI.

All methods return an :class:`Envelope` — a ``dict[str, Any]`` subclass
whose ``__str__`` emits canonical JSON at the Agno wire boundary.
Python callers access fields directly via ``env["ok"]``, ``env["data"]``,
etc.

SECURITY: SQL literals are escaped in :mod:`.sql`; subprocess calls
are list-of-args with ``shell=False`` always; ``list_tools`` refuses
paths outside the workspace.
"""

from __future__ import annotations

import logging
import os
import subprocess
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import yaml

from agno.tools import Toolkit

from agents.config import IBMI_CLI, IBMI_CLI_TIMEOUT, USER_TOOLS_DIR
from agents.utils.tools import get_toolsets, list_toolsets

from ._env import _scrub_child_env
from .dispatch import CommandSpec, _parse_cli_envelope
from .envelope import (
    PREFLIGHT_AMBIGUOUS_DISCOVERY,
    PREFLIGHT_FILE_NOT_FOUND,
    PREFLIGHT_INVALID_YAML,
    PREFLIGHT_NO_DISCOVERY_SOURCE,
    PREFLIGHT_UNKNOWN_TOOLSET,
    RUNTIME_CLI_NOT_FOUND,
    RUNTIME_CLI_TIMEOUT,
    Envelope,
    PreflightError,
    _error_envelope,
    _python_success_envelope,
)
from .preflight import (
    parse_tool_parameters,
    require_absolute_path,
    require_inquiry_verb,
    require_length_bounds,
    require_pase_enabled,
    require_toolset_scope,
    require_workspace_path,
)
from .sql import (
    pase_call_wrap,
    qcmdexc_wrap,
    services_info_query,
)

logger = logging.getLogger(__name__)
```

Inside the class body, the only line you touch is the `_log` call site:
```python
getattr(logger, level)("ibmi_cli.invoke", extra=extra)
```
— the event string `"ibmi_cli.invoke"` MUST remain unchanged (operators
grep for this string in logs). The logger object now lives under
`agents.tools.ibmi_cli.toolkit` instead of `agents.tools.ibmi_cli`,
which is an expected log-name shift; the event name is the stable anchor.

Everything else in the class body — method bodies, docstrings, argument
signatures, return shapes — is a literal copy-paste from the old file.
Do not rewrite or "improve" any method.

### Step 8 — Write `agents/tools/ibmi_cli/__init__.py`

The single source of the public package surface. Re-export every symbol
that external callers (production + tests) import. Use an explicit
`__all__` to document intent.

```python
"""IBM i CLI toolkit — wraps the ``ibmi`` binary for DB and CL interaction.

SECURITY: SQL literals are escaped by doubling single quotes (Db2 rule);
f-string SQL is prohibited. Subprocess calls are list-of-args with
``shell`` disabled. ``list_tools`` refuses paths outside the workspace.

Every tool returns an :class:`Envelope` — a ``dict[str, Any]`` subclass
that stringifies to canonical JSON at the Agno wire boundary. Every
failure path produces the same nested shape:
``{ok: False, command, error: {code, message, details?}, ixora}``.
``ixora.source`` is one of ``"preflight"``, ``"cli"``, ``"runtime"``, or ``"python"``.

Package layout (one concern per submodule):

- :mod:`._env` — child-process env scrubbing (§A)
- :mod:`.envelope` — Envelope, PreflightError, error codes, factories (§B)
- :mod:`.sql` — pure SQL builders (§C)
- :mod:`.preflight` — pure validators returning ``PreflightError | None`` (§D)
- :mod:`.dispatch` — CommandSpec + CLI envelope parser (§E)
- :mod:`.toolkit` — :class:`IBMiCLITools` Agno Toolkit class (§F + §G)
"""

from __future__ import annotations

# --- Environment (§A) ------------------------------------------------
from ._env import _scrub_child_env

# --- Envelope types + error codes (§B) -------------------------------
from .envelope import (
    ENVELOPE_MISSING_OK,
    ENVELOPE_PARSE_FAILURE,
    PREFLIGHT_AMBIGUOUS_DISCOVERY,
    PREFLIGHT_FILE_NOT_FOUND,
    PREFLIGHT_INVALID_JSON,
    PREFLIGHT_INVALID_YAML,
    PREFLIGHT_NO_DISCOVERY_SOURCE,
    PREFLIGHT_PASE_DISABLED,
    PREFLIGHT_PASE_LENGTH,
    PREFLIGHT_PASE_RELATIVE_PATH,
    PREFLIGHT_PATH_OUTSIDE_WORKSPACE,
    PREFLIGHT_READ_ONLY_VIOLATION,
    PREFLIGHT_TOOL_NOT_IN_SCOPE,
    PREFLIGHT_UNKNOWN_TOOLSET,
    RUNTIME_CLI_NOT_FOUND,
    RUNTIME_CLI_TIMEOUT,
    RUNTIME_EXIT_CODE,
    Envelope,
    PreflightError,
)

# --- SQL builders (§C) ------------------------------------------------
from .sql import (
    _escape_sql_literal,
    pase_call_wrap,
    qcmdexc_wrap,
    services_info_query,
)

# --- Dispatch primitives (§E) ----------------------------------------
from .dispatch import CommandSpec

# --- Toolkit class (§F + §G) -----------------------------------------
from .toolkit import IBMiCLITools

__all__ = [
    # Toolkit — the primary export, used by all production consumers
    "IBMiCLITools",
    # Envelope types
    "Envelope",
    "CommandSpec",
    "PreflightError",
    # Env helper — imported by tests
    "_scrub_child_env",
    # SQL builders — pure functions, imported by tests
    "_escape_sql_literal",
    "qcmdexc_wrap",
    "pase_call_wrap",
    "services_info_query",
    # Error codes — imported by tests + referenced internally
    "ENVELOPE_MISSING_OK",
    "ENVELOPE_PARSE_FAILURE",
    "PREFLIGHT_AMBIGUOUS_DISCOVERY",
    "PREFLIGHT_FILE_NOT_FOUND",
    "PREFLIGHT_INVALID_JSON",
    "PREFLIGHT_INVALID_YAML",
    "PREFLIGHT_NO_DISCOVERY_SOURCE",
    "PREFLIGHT_PASE_DISABLED",
    "PREFLIGHT_PASE_LENGTH",
    "PREFLIGHT_PASE_RELATIVE_PATH",
    "PREFLIGHT_PATH_OUTSIDE_WORKSPACE",
    "PREFLIGHT_READ_ONLY_VIOLATION",
    "PREFLIGHT_TOOL_NOT_IN_SCOPE",
    "PREFLIGHT_UNKNOWN_TOOLSET",
    "RUNTIME_CLI_NOT_FOUND",
    "RUNTIME_CLI_TIMEOUT",
    "RUNTIME_EXIT_CODE",
]
```

Ruff's `"__init__.py" = ["F401", "F403"]` rule (pyproject.toml line 60) already
silences unused-import warnings for re-exports, so this file is clean without
any `# noqa` markers.

### Step 9 — Delete the old file

Use the Bash tool:
`rm agents/tools/ibmi_cli.py`

This is the final step because once the directory exists the old file would
otherwise shadow or conflict with the package.

### Step 10 — Validate everything end-to-end

Run the three validation commands. All must exit 0:

1. `uv run ruff check .`
2. `uv run mypy . --config-file pyproject.toml`
3. `uv run pytest tests/tools/test_ibmi_cli.py -v`

If any of those fail, fix the issue (almost always an import oversight —
either a missing symbol in `__init__.py` or a relative-import typo in one
of the submodules) and re-run. Do NOT suppress warnings with `# noqa` or
`# type: ignore`; the refactor is pure motion and should not introduce any
new lint or type issues.

### Step 11 — Smoke-check the four production import sites

One-liners — each must exit 0:

```bash
uv run python -c "from agents.tools.ibmi_cli import IBMiCLITools; IBMiCLITools(); print('agent_builder path OK')"
uv run python -c "from agents.tools.ibmi_cli import IBMiCLITools; t = IBMiCLITools(toolsets=['performance']); print('scoped path OK')"
uv run python -c "from agents.tools.ibmi_cli import IBMiCLITools; t = IBMiCLITools(); assert 'run_sql' in [f.__name__ for f in t.tools]; print('toolkit wiring OK')"
uv run python -c "from agents.utils.toolsets import ibmi_cli_tools; ibmi_cli_tools(); print('toolsets factory OK')"
```

### Rules — read before you paste

- **Do not rewrite logic.** Every function body, method body, and docstring
  is a literal copy-paste from the old file. The only lines you type from
  scratch are the new `from ... import ...` statements at the top of each
  submodule and the re-export block in `__init__.py`.
- **Do not rename anything.** Internal names (`_escape_sql_literal`,
  `_parse_cli_envelope`, `_dispatch`, etc.) keep their leading underscores.
  The tests already import `_escape_sql_literal` and `_scrub_child_env` —
  renaming would break them.
- **Do not add `__all__` to submodules.** Only `__init__.py` gets an
  `__all__`. Submodules rely on underscore-prefixing as their
  public/private signal.
- **Do not add tests.** The 18 existing tests already cover the split
  contract — they import the full public surface and exercise every
  method that can be exercised without a live `ibmi` binary.
- **Do not touch `tests/tools/test_ibmi_cli.py`, `pyproject.toml`,
  `agents/utils/toolsets.py`, `agents/agent_builder.py`,
  `agents/experimental/system_health_cli.py`, or `registry/__init__.py`.**
  If you find yourself needing to edit any of these, your split is wrong
  — stop, re-read the public surface in `__init__.py`, and fix the
  re-export.
- **Security invariants that MUST survive:**
  - `_escape_sql_literal` is the ONLY place SQL literals are escaped.
    Both `qcmdexc_wrap`, `pase_call_wrap`, and `services_info_query`
    must still call it.
  - `subprocess.run` in `_dispatch` must still be called with
    `shell=False` and `env=_scrub_child_env()`.
  - The `logger.info("ibmi_cli.invoke", extra=extra)` call in `_log`
    must still exist with that exact event name.
- **Docker restart:** CLAUDE.md says to restart `agentos-api` after Python
  changes. You do NOT need to do this in the execute step of this plan —
  there is no live service to validate against, and the validation gate
  is the pytest suite + ruff + mypy. A restart is appropriate only if the
  user later wants to smoke-test the live agent; note this in the summary
  but do not run it as part of the task.
  </action>
  <verify>
    <automated>
      # All five gates. Each must exit 0. Run sequentially — later gates
      # depend on earlier gates passing.

      # 1. Layout check — new package exists, old file is gone.
      test -f agents/tools/ibmi_cli/__init__.py
      test -f agents/tools/ibmi_cli/_env.py
      test -f agents/tools/ibmi_cli/envelope.py
      test -f agents/tools/ibmi_cli/sql.py
      test -f agents/tools/ibmi_cli/preflight.py
      test -f agents/tools/ibmi_cli/dispatch.py
      test -f agents/tools/ibmi_cli/toolkit.py
      ! test -f agents/tools/ibmi_cli.py

      # 2. Every symbol the tests import resolves — catches missing re-exports.
      uv run python -c "from agents.tools.ibmi_cli import (ENVELOPE_PARSE_FAILURE, PREFLIGHT_AMBIGUOUS_DISCOVERY, PREFLIGHT_NO_DISCOVERY_SOURCE, PREFLIGHT_READ_ONLY_VIOLATION, PREFLIGHT_TOOL_NOT_IN_SCOPE, RUNTIME_CLI_TIMEOUT, CommandSpec, Envelope, IBMiCLITools, _escape_sql_literal, _scrub_child_env, pase_call_wrap, qcmdexc_wrap, services_info_query); print('imports OK')"

      # 3. Lint.
      uv run ruff check .

      # 4. Type check.
      uv run mypy . --config-file pyproject.toml

      # 5. Test suite — all 18 tests must pass unchanged.
      uv run pytest tests/tools/test_ibmi_cli.py -v
    </automated>
  </verify>
  <done>
    - `agents/tools/ibmi_cli.py` no longer exists
    - `agents/tools/ibmi_cli/` package exists with 7 files: `__init__.py`, `_env.py`, `envelope.py`, `sql.py`, `preflight.py`, `dispatch.py`, `toolkit.py`
    - All 14 symbols from the test import block resolve via `from agents.tools.ibmi_cli import <name>`
    - All 4 production import sites (`registry/__init__.py`, `agents/agent_builder.py`, `agents/utils/toolsets.py`, `agents/experimental/system_health_cli.py`) are unchanged
    - `tests/tools/test_ibmi_cli.py` is unchanged
    - `uv run ruff check .` exits 0
    - `uv run mypy . --config-file pyproject.toml` exits 0
    - `uv run pytest tests/tools/test_ibmi_cli.py -v` reports 18 passed
    - `_escape_sql_literal` exists in exactly one location (`sql.py`)
    - `subprocess.run` is called in exactly one location (`toolkit.py` inside `_dispatch`) with `shell=False` and `env=_scrub_child_env()`
    - `logger.info("ibmi_cli.invoke", ...)` call site exists verbatim in `toolkit.py`
  </done>
</task>

</tasks>

<verification>
This plan is one task, but the task has five independent verification gates
that together prove the refactor preserves every contract:

1. **Filesystem layout** — the 7 new files exist and the old file is gone.
2. **Import surface** — every symbol the tests import resolves.
3. **Ruff** — line-length, unused imports, style.
4. **Mypy** — type annotations still check, relative imports still resolve,
   no cycles.
5. **Pytest** — all 18 existing tests pass unchanged against the new layout.

If gate 2 fails, you are missing a re-export in `__init__.py` — the error
message will name the missing symbol. If gate 3 fails, check for unused
imports in the submodules (an `F401`) — `__init__.py` is already exempt via
`pyproject.toml`. If gate 4 fails, look for circular relative imports (most
likely `toolkit.py` → `dispatch.py` → `envelope.py` is a DAG so this should
not happen, but mypy also catches stale type-annotation strings). If gate 5
fails, read the pytest error — it's almost always a missing re-export that
gate 2 somehow let through (e.g. the test file grew a new import since this
plan was written).

No manual verification is needed; every gate is automated.
</verification>

<success_criteria>
The refactor succeeds when:

- The 1029-line `agents/tools/ibmi_cli.py` is replaced by a package with six
  submodules of one concern each (§A–§G mapped to `_env`, `envelope`, `sql`,
  `preflight`, `dispatch`, `toolkit`).
- `from agents.tools.ibmi_cli import IBMiCLITools` continues to work across
  all four production consumers (registry, agent_builder, toolsets,
  experimental/system_health_cli) with zero edits to those files.
- All 14 symbols imported by `tests/tools/test_ibmi_cli.py` resolve from the
  package root without any edits to the test file.
- `uv run pytest tests/tools/test_ibmi_cli.py -v` reports 18 passed.
- `uv run ruff check .` is clean.
- `uv run mypy . --config-file pyproject.toml` is clean.
- The security story is preserved byte-for-byte:
  - `_escape_sql_literal` has exactly one definition (in `sql.py`).
  - `subprocess.run` is called in exactly one location (`toolkit.py` inside
    `_dispatch`) and still uses `shell=False` and `env=_scrub_child_env()`.
  - The `logger.info("ibmi_cli.invoke", extra=...)` structured log call
    exists verbatim in `toolkit.py`.
- No new abstractions, no new indirection, no new tests, no new dependencies.
</success_criteria>

<output>
After completion, update `.claude/tasks/todo.md` with a brief review section
noting:
- The 8 file operations performed (1 delete + 7 creates)
- Which section mapped to which new file (§A → _env.py, §B → envelope.py, etc.)
- The one symbol that crossed a section boundary: `_EXIT_SUCCESS` moved from §A
  to `dispatch.py` to keep `_env.py` purely about environment handling
- The log-name shift observation (`agents.tools.ibmi_cli` →
  `agents.tools.ibmi_cli.toolkit`) with the note that the event string
  `"ibmi_cli.invoke"` is the stable grep anchor and is unchanged
- Confirmation that all five verification gates passed

This is a quick/ task, so no formal `.planning/phases/.../SUMMARY.md` is needed.
</output>
</content>
</invoke>