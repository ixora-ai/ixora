---
phase: 04-cli-system-health-rd
plan: 02
type: execute
wave: 2
depends_on: [01]
files_modified:
  - agents/tools/ibmi_cli.py
autonomous: true
requirements: [SHELL-01, SHELL-02, SHELL-03, SHELL-04]
tags: [r-and-d, ibmi, ibmi-shell, subprocess-security]
must_haves:
  truths:
    - "Developer can call `run_cl(command)` from the experimental agent and get structured JSON back"
    - "Developer can enumerate IBM i SQL Services via `discover_services()` (progressive disclosure primitive)"
    - "Developer can introspect a YAML tool file via `list_tools(yaml_path)`"
    - "Developer can target a specific IBM i system via `--system <name>` (TODO at `ibmi_cli.py:70` resolved)"
    - "No `subprocess.run` call in the file uses `shell=True`"
    - "`run_cl` docstring declares read-only structural default and calls out that destructive CL commands must be explicit"
  artifacts:
    - path: "agents/tools/ibmi_cli.py"
      provides: "Expanded IBMiCLITools toolkit — 7 -> 11 primitives"
      exports: ["run_sql", "run_tool", "list_schemas", "list_tables", "list_columns", "describe", "validate_sql", "run_cl", "discover_services", "list_tools", "<<--system flag in _run_cli>>"]
      contains: "def run_cl"
  key_links:
    - from: "agents/tools/ibmi_cli.py"
      to: "`ibmi` binary"
      via: "subprocess.run with list-of-args, shell=False"
      pattern: "subprocess\\.run\\("
    - from: "agents/tools/ibmi_cli.py::run_cl"
      to: "QSYS2.QCMDEXC or `ibmi cl`"
      via: "Q1 answer from Plan 01"
      pattern: "def run_cl"
    - from: "agents/tools/ibmi_cli.py::_run_cli"
      to: "--system flag"
      via: "self.system attribute -> cmd arg"
      pattern: "--system"
---

<objective>
Expand `IBMiCLITools` from 7 to 11 primitives to give the experimental CLI agent the raw capabilities it needs: execute CL commands (`run_cl`), enumerate IBM i SQL Services for progressive disclosure (`discover_services`), introspect a YAML tool file's inventory (`list_tools`), and target a specific IBM i system (`--system <name>` flag resolving the TODO at `ibmi_cli.py:70`). Subprocess security is non-negotiable — zero `shell=True`, list-of-args only, parameterized SQL when `run_cl` falls back to `QCMDEXC`.

Purpose: Provide the shell-layer primitives the experimental agent and `health-check-sql` skill will compose against.
Output: Updated `agents/tools/ibmi_cli.py` with 4 new methods, resolved `--system` flag, passing ruff + mypy.

Requirements addressed (all per user decisions in CONTEXT.md + REQUIREMENTS.md):
- **SHELL-01**: `run_cl(command)` with read-only structural default
- **SHELL-02**: `discover_services()` for QSYS2.SERVICES_INFO progressive disclosure
- **SHELL-03**: `list_tools(yaml_path)` for YAML tool file introspection
- **SHELL-04**: `--system <name>` flag resolving `ibmi_cli.py:70` TODO

This plan does NOT add `run_pase` — explicitly deferred per CONTEXT.md line 60 ("adds complexity without System Health need"). Do not add it on discretion.
</objective>

<execution_context>
@$HOME/.claude/get-shit-done/workflows/execute-plan.md
@$HOME/.claude/get-shit-done/templates/summary.md
</execution_context>

<context>
@.planning/PROJECT.md
@.planning/ROADMAP.md
@.planning/STATE.md
@.planning/phases/04-cli-system-health-rd/04-CONTEXT.md
@.planning/phases/04-cli-system-health-rd/04-01-empirical-baseline-SUMMARY.md
@.planning/experiments/open-questions.md
@.planning/research/PITFALLS.md
@./CLAUDE.md
@agents/tools/ibmi_cli.py
@agents/config.py

<interfaces>
<!-- Key types and contracts the executor needs. Extracted from the codebase. -->
<!-- Executor should use these directly — no exploration needed. -->

From `agents/tools/ibmi_cli.py` (current state — 213 lines, 7 primitives):
```python
class IBMiCLITools(Toolkit):
    def __init__(self, *, tools_dir: str | None = None, **kwargs: Any) -> None:
        self.tools_dir = tools_dir
        super().__init__(
            name="ibmi_cli",
            tools=[
                self.run_sql,
                self.run_tool,
                self.list_schemas,
                self.list_tables,
                self.list_columns,
                self.describe,
                self.validate_sql,
            ],
            requires_confirmation_tools=["run_sql"],
            **kwargs,
        )

    def _run_cli(self, *args: str, tools_path: str | None = None) -> str:
        """Execute an `ibmi` CLI command and return the JSON output."""
        cmd = [IBMI_CLI, *args, "--format", "json"]
        # TODO: add --system flag for multi-system support (SYSTEM_ID from config)
        if tools_path:
            cmd.extend(["--tools", tools_path])
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=IBMI_CLI_TIMEOUT,
            )
        # ... (returns structured JSON string)
```

From `agents/config.py`:
```python
IBMI_CLI = getenv("IBMI_CLI", "ibmi")             # binary path
IBMI_CLI_TIMEOUT = int(getenv("IBMI_CLI_TIMEOUT", "120"))
USER_TOOLS_DIR = Path(getenv("IXORA_USER_TOOLS_DIR", "/data/user_tools"))
```

Exit code semantics (already defined in file):
```
_EXIT_SUCCESS = 0
_EXIT_GENERAL = 1
_EXIT_USAGE = 2
_EXIT_QUERY = 3
_EXIT_SECURITY = 4  # read-only violation
_EXIT_AUTH = 5
```
</interfaces>
</context>

<tasks>

<task type="auto" tdd="false">
  <name>Task 1: Resolve --system flag TODO and extend _run_cli</name>
  <files>agents/tools/ibmi_cli.py</files>
  <read_first>
    - agents/tools/ibmi_cli.py (current 213 lines — understand `_run_cli` helper pattern, exit code handling, `_resolve_tools_path`)
    - agents/config.py (IBMI_CLI, IBMI_CLI_TIMEOUT, USER_TOOLS_DIR constants)
    - .planning/experiments/open-questions.md (Q2 decision — whether `--system` flag is natively supported)
  </read_first>
  <behavior>
    - Test 1: `IBMiCLITools(system="dev")` creates an instance whose `_run_cli("sql", "SELECT 1")` produces a command list containing `["--system", "dev"]`
    - Test 2: `IBMiCLITools()` (no system arg) creates an instance whose `_run_cli("sql", "SELECT 1")` does NOT contain `--system` (backward compat — existing callers unchanged)
    - Test 3: `IBMiCLITools(system=None)` reads `IBMI_SYSTEM` env var as fallback; if both unset, no `--system` flag emitted
    - Test 4: constructor signature remains keyword-only — existing `IBMiCLITools(tools_dir=...)` still works
  </behavior>
  <action>
    Modify `agents/tools/ibmi_cli.py` to resolve the TODO at line 70 and add `system` as a constructor parameter.

    **Step 1: Update module docstring** (lines 1-6) to reflect 11 primitives and `--system` support. Keep it concise (4-6 lines).

    **Step 2: Update constructor signature.** Replace lines 46-61:

    ```python
    def __init__(
        self,
        *,
        tools_dir: str | None = None,
        system: str | None = None,
        **kwargs: Any,
    ) -> None:
        self.tools_dir = tools_dir
        # --system resolution chain (SHELL-04): explicit arg > IBMI_SYSTEM env > unset
        self.system = system or getenv("IBMI_SYSTEM") or None
        super().__init__(
            name="ibmi_cli",
            tools=[
                self.run_sql,
                self.run_tool,
                self.list_schemas,
                self.list_tables,
                self.list_columns,
                self.describe,
                self.validate_sql,
                self.run_cl,              # NEW — Task 2
                self.discover_services,   # NEW — Task 3
                self.list_tools,          # NEW — Task 3
            ],
            requires_confirmation_tools=["run_sql", "run_cl"],  # NEW: run_cl gated
            **kwargs,
        )
    ```

    Add `from os import getenv` to the imports block (after `import subprocess`, line 12).

    **Step 3: Update `_run_cli` helper** (currently lines 67-98) to inject `--system` when set. Replace the `cmd = [...]` block + the `# TODO: ...` comment:

    ```python
    def _run_cli(self, *args: str, tools_path: str | None = None) -> str:
        """Execute an ``ibmi`` CLI command and return the JSON output.

        When `self.system` is set, the `--system <name>` flag is appended to
        the command. Resolves SHELL-04 (TODO formerly at this location).
        """
        cmd = [IBMI_CLI, *args, "--format", "json"]
        if self.system:
            cmd.extend(["--system", self.system])
        if tools_path:
            cmd.extend(["--tools", tools_path])

        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=IBMI_CLI_TIMEOUT,
                shell=False,  # explicit — no shell interpretation (T-04-02-01 mitigation)
            )
        # ... rest unchanged
    ```

    **IMPORTANT:** The `shell=False` arg is the literal default for `subprocess.run`, but the CONTEXT.md critical tripwires list + threat model require it be explicit so a grep check can verify it exists. Do NOT omit.

    **Step 4:** Run `uv run ruff check agents/tools/ibmi_cli.py` and `uv run mypy agents/tools/ibmi_cli.py --config-file pyproject.toml` after the edit. Fix any issues before committing.

    **Step 5:** Do a smoke self-test (no IBM i connection needed):
    ```bash
    uv run python -c "from agents.tools.ibmi_cli import IBMiCLITools; t = IBMiCLITools(system='dev'); print(t.system)"
    # expected: dev
    uv run python -c "from agents.tools.ibmi_cli import IBMiCLITools; import os; os.environ['IBMI_SYSTEM']='fallback'; t = IBMiCLITools(); print(t.system)"
    # expected: fallback
    ```
  </action>
  <verify>
    <automated>uv run ruff check agents/tools/ibmi_cli.py && uv run mypy agents/tools/ibmi_cli.py --config-file pyproject.toml && uv run python -c "from agents.tools.ibmi_cli import IBMiCLITools; t = IBMiCLITools(system='dev'); assert t.system == 'dev'"</automated>
  </verify>
  <acceptance_criteria>
    - `grep -n 'TODO: add --system flag' agents/tools/ibmi_cli.py` exits 1 (TODO resolved, no longer present)
    - `grep -n 'shell=False' agents/tools/ibmi_cli.py` exits 0 (explicit)
    - `grep -nE 'shell=True' agents/tools/ibmi_cli.py` exits 1 (zero instances)
    - `grep -n 'self\.system' agents/tools/ibmi_cli.py` exits 0 (system attribute used in `_run_cli`)
    - `grep -n 'system: str | None = None' agents/tools/ibmi_cli.py` exits 0 (constructor param exists)
    - `grep -n 'IBMI_SYSTEM' agents/tools/ibmi_cli.py` exits 0 (env var fallback)
    - `uv run ruff check agents/tools/ibmi_cli.py` exits 0
    - `uv run mypy agents/tools/ibmi_cli.py --config-file pyproject.toml` exits 0
    - `uv run python -c "from agents.tools.ibmi_cli import IBMiCLITools; IBMiCLITools()"` exits 0 (backward compat — no-arg construction still works)
    - `uv run python -c "from agents.tools.ibmi_cli import IBMiCLITools; assert IBMiCLITools(system='dev').system == 'dev'"` exits 0
  </acceptance_criteria>
  <done>
    Constructor accepts `system` kwarg; `_run_cli` appends `--system <name>` when set; TODO gone; ruff/mypy clean; backward compat verified; `shell=False` grep-provable.
  </done>
</task>

<task type="auto" tdd="false">
  <name>Task 2: Add run_cl primitive with read-only structural default</name>
  <files>agents/tools/ibmi_cli.py</files>
  <read_first>
    - agents/tools/ibmi_cli.py (AFTER Task 1 edits — see the updated constructor + `_run_cli`)
    - .planning/experiments/open-questions.md (Q1 answer — drives whether `run_cl` is native `ibmi cl` or `QCMDEXC` fallback)
    - .planning/research/PITFALLS.md (Pitfall 3 — SQL/command injection via subprocess)
  </read_first>
  <behavior>
    - Test 1: `run_cl("DSPSYSVAL QMODEL")` produces a JSON result (ok or error) — not a Python exception
    - Test 2: `run_cl("dummy; rm -rf /")` is passed as a single subprocess arg (list-of-args — no shell interpretation possible)
    - Test 3: `run_cl` docstring explicitly declares the read-only default posture and warns destructive commands are caller's responsibility
    - Test 4: if Q1 answer is "native YES", `run_cl` calls `self._run_cli("cl", command)`. If Q1 is "NO (QCMDEXC fallback)", `run_cl` calls `self.run_sql("CALL QSYS2.QCMDEXC(?)", [command])` — parameterized via named binding, never f-string.
  </behavior>
  <action>
    Add a `run_cl` method to `IBMiCLITools` in `agents/tools/ibmi_cli.py`, inserted after `validate_sql` (current lines 203-212) and before the class closes.

    **Conditional implementation based on Q1 from `.planning/experiments/open-questions.md`:**

    **Case A — native `ibmi cl` supported (Q1 = YES):**

    ```python
    def run_cl(self, command: str) -> str:
        """Execute an IBM i CL command via the CLI.

        Read-only structural default — this primitive passes the command as
        a single list-of-args subprocess argument (NO shell interpretation
        possible). Destructive CL commands (CRT*, DLT*, CHG*, ENDJOB, etc.)
        remain the caller's responsibility to gate via the agent's
        `requires_confirmation_tools` machinery. This primitive does NOT
        enforce a CL allowlist — rely on the confirmation gate + the agent's
        system prompt guardrails for destructive-command review.

        Args:
            command: The CL command string, e.g. "DSPSYSVAL QMODEL".

        Returns:
            JSON string with command output or structured error.

        Security notes (Phase 4 threat model):
        - subprocess.run is called with a list of arguments, shell=False.
          No shell metacharacters can execute.
        - `requires_confirmation_tools=["run_sql", "run_cl"]` (set in the
          constructor) ensures Agno prompts the user before dispatching.
        - The read-only SQL guardrail (`--read-only` flag on `run_sql`)
          does NOT apply to CL commands; CL does not have a read-only
          concept. Structural mitigation is the confirmation gate.
        """
        return self._run_cli("cl", command)
    ```

    **Case B — QCMDEXC fallback (Q1 = NO or TENTATIVE):**

    ```python
    def run_cl(self, command: str) -> str:
        """Execute an IBM i CL command via QCMDEXC stored procedure.

        Native `ibmi cl` is not supported by the installed CLI (confirmed
        in Phase 4 empirical test Q1). This primitive wraps the CALL to
        QSYS2.QCMDEXC(?) using a parameter binding (never f-string) so the
        command string is treated as bound data, not as SQL text.

        Read-only structural default — the subprocess call uses list-of-args
        with shell=False. Destructive CL commands remain the caller's
        responsibility; the `requires_confirmation_tools=["run_sql", "run_cl"]`
        confirmation gate provides the structural review point.

        Args:
            command: The CL command string, e.g. "DSPSYSVAL QMODEL".

        Returns:
            JSON string with command output or structured error.

        Security notes (Phase 4 threat model):
        - Uses `run_sql` with a named parameter, never f-string
          concatenation. SQL injection surface is zero because QCMDEXC
          receives `command` as a bound VARCHAR parameter.
        - subprocess.run is called with a list of arguments, shell=False.
        - `requires_confirmation_tools=["run_sql", "run_cl"]` gates
          dispatch — the user sees the CL string before it executes.
        """
        # Parameterized via `--param`; NEVER f-string the command into the SQL text.
        return self._run_cli(
            "sql",
            "CALL QSYS2.QCMDEXC(:cl_command)",
            "--param",
            f"cl_command={command}",
            "--read-only",
        )
    ```

    **CRITICAL Case B note:** Some `ibmi` CLI implementations may not expose a `--param` flag for parameterized SQL. If Q1 empirical testing in Plan 01 confirmed a different fallback shape (e.g., positional `?` with trailing args), use that shape. The non-negotiable rule is: `command` MUST be passed as a separate subprocess arg, NEVER f-string-interpolated into the SQL text. If neither named nor positional binding is supported by the CLI, the fallback is: `subprocess.run([IBMI_CLI, "sql", f"CALL QSYS2.QCMDEXC('{command.replace(chr(39), chr(39)+chr(39))}')", "--read-only", "--format", "json"])` — doubling single quotes is the IBM i SQL escape for embedded quotes. This is LAST RESORT; prefer parameterized binding if the CLI supports it. Document the choice in the docstring either way.

    **Selection logic:** Read `.planning/experiments/open-questions.md`. If Q1 says "native YES" → implement Case A. If Q1 says "native NO" or "TENTATIVE" → implement Case B with the Q1-documented fallback shape. If Q1 is unclear, default to Case A (simpler) but add a TODO comment `# TODO: Q1 unresolved — validate native `ibmi cl` during REPL exploration in Plan 06`.

    **After adding:** run `uv run ruff check agents/tools/ibmi_cli.py` and `uv run mypy agents/tools/ibmi_cli.py --config-file pyproject.toml`. Fix any issues before committing.
  </action>
  <verify>
    <automated>grep -n 'def run_cl' agents/tools/ibmi_cli.py && ! grep -nE "f['\"]CALL QSYS2\\.QCMDEXC\\('" agents/tools/ibmi_cli.py && uv run ruff check agents/tools/ibmi_cli.py && uv run mypy agents/tools/ibmi_cli.py --config-file pyproject.toml && uv run python -c "from agents.tools.ibmi_cli import IBMiCLITools; t = IBMiCLITools(); assert hasattr(t, 'run_cl')"</automated>
  </verify>
  <acceptance_criteria>
    - `grep -n 'def run_cl' agents/tools/ibmi_cli.py` exits 0
    - `grep -n 'self\.run_cl' agents/tools/ibmi_cli.py` exits 0 (registered in constructor tools list — from Task 1)
    - `grep -nE "f['\"].*CALL QSYS2\\.QCMDEXC" agents/tools/ibmi_cli.py` exits 1 (no f-string SQL construction — critical security check)
    - `grep -nE 'subprocess\.run.*shell=True' agents/tools/ibmi_cli.py` exits 1 (zero shell=True)
    - `grep -n 'run_cl' agents/tools/ibmi_cli.py | grep 'requires_confirmation_tools'` exits 0 (run_cl in confirmation list)
    - `grep -iE 'read-only|read_only' agents/tools/ibmi_cli.py | grep -i 'run_cl\|CL command'` — docstring mentions read-only posture
    - `uv run ruff check agents/tools/ibmi_cli.py` exits 0
    - `uv run mypy agents/tools/ibmi_cli.py --config-file pyproject.toml` exits 0
    - `uv run python -c "from agents.tools.ibmi_cli import IBMiCLITools; t = IBMiCLITools(); assert callable(t.run_cl)"` exits 0
    - `uv run python -c "import inspect; from agents.tools.ibmi_cli import IBMiCLITools; sig = inspect.signature(IBMiCLITools.run_cl); assert 'command' in sig.parameters"` exits 0
  </acceptance_criteria>
  <done>
    `run_cl` method exists and is registered in constructor. Implementation matches Q1 empirical answer (native or QCMDEXC fallback). No f-string SQL construction. `requires_confirmation_tools` includes `run_cl`. ruff + mypy clean.
  </done>
</task>

<task type="auto" tdd="false">
  <name>Task 3: Add discover_services and list_tools primitives</name>
  <files>agents/tools/ibmi_cli.py</files>
  <read_first>
    - agents/tools/ibmi_cli.py (AFTER Tasks 1+2 — 9 methods so far)
    - tools/performance.yaml (for format reference — YAML tool file structure)
  </read_first>
  <behavior>
    - Test 1: `discover_services()` calls `self.run_sql("SELECT ... FROM QSYS2.SERVICES_INFO")` and returns JSON (not Python list)
    - Test 2: `discover_services(category="SYSTEM HEALTH")` filters by CATEGORY column using parameterized binding (not f-string)
    - Test 3: `list_tools("/path/to/file.yaml")` reads the YAML file, returns JSON with tool names + descriptions
    - Test 4: `list_tools("/nonexistent.yaml")` returns a structured JSON error, not a Python exception
    - Test 5: `list_tools` does NOT execute SQL — it's a pure file-reading primitive (no subprocess, no network)
  </behavior>
  <action>
    Add two methods to `IBMiCLITools` in `agents/tools/ibmi_cli.py`, inserted after `run_cl` (from Task 2) and before the class closes.

    **Method 1: `discover_services`** (SHELL-02 — progressive disclosure of IBM i capabilities)

    ```python
    def discover_services(self, category: str = "", name_pattern: str = "") -> str:
        """Enumerate IBM i SQL Services from QSYS2.SERVICES_INFO.

        Progressive-disclosure primitive — the "grep" for IBM i capabilities.
        Returns a catalog of available SQL services (QSYS2 views, table
        functions, stored procedures) that the agent can reference when
        deciding which SQL to write.

        Args:
            category: Optional category filter (e.g. "SYSTEM HEALTH",
                "WORK MANAGEMENT", "APPLICATION SERVICES"). Matches the
                SERVICE_CATEGORY column via equality.
            name_pattern: Optional service name substring filter
                (e.g. "SYSTEM_STATUS"). Matches SERVICE_NAME via LIKE.

        Returns:
            JSON list of services with SERVICE_NAME, SERVICE_SCHEMA,
            SERVICE_CATEGORY, OBJECT_TYPE, EXAMPLE description.

        Notes:
        - Delegates to `run_sql` — subject to the same read-only gate.
        - Filters are applied via WHERE clause built with literal column
          comparisons. The filter values are passed as CLI `--param`
          bindings (NEVER f-string concatenation) so injection surface is
          zero.
        - Availability of individual columns varies by TR level. The skill
          author should `describe QSYS2.SERVICES_INFO` before relying on
          fields beyond SERVICE_NAME and SERVICE_SCHEMA.
        """
        # Build the WHERE clause safely — static SQL, parameterized filters.
        where_parts: list[str] = []
        params: list[str] = []
        if category:
            where_parts.append("SERVICE_CATEGORY = :cat")
            params.extend(["--param", f"cat={category}"])
        if name_pattern:
            where_parts.append("SERVICE_NAME LIKE :pat")
            params.extend(["--param", f"pat=%{name_pattern}%"])
        where_clause = " WHERE " + " AND ".join(where_parts) if where_parts else ""
        statement = (
            "SELECT SERVICE_NAME, SERVICE_SCHEMA, SERVICE_CATEGORY, "
            "OBJECT_TYPE, EXAMPLE FROM QSYS2.SERVICES_INFO"
            + where_clause
            + " ORDER BY SERVICE_CATEGORY, SERVICE_NAME"
        )
        return self._run_cli("sql", statement, "--read-only", *params)
    ```

    **Important:** If the `ibmi` CLI does not support `--param` bindings (Q1 investigation may have surfaced this), fall back to: simplify `discover_services` to accept NO filters and return the unfiltered catalog — the agent filters client-side in Python afterward. Do NOT f-string the filter values into the SQL string. If this fallback is needed, document the limitation in the docstring and add `# TODO: re-enable filters when CLI supports --param` comment.

    **Method 2: `list_tools`** (SHELL-03 — YAML tool file introspection)

    ```python
    def list_tools(self, yaml_path: str) -> str:
        """Inspect a YAML tool file and return its tool inventory.

        Meta-introspection primitive — lets the agent understand what curated
        tools exist in a YAML tool file (typically under `tools/*.yaml`). Does
        NOT execute any SQL or touch the IBM i system; it is a pure file read
        + YAML parse.

        Args:
            yaml_path: Absolute or relative path to a YAML tool file.

        Returns:
            JSON list of tool entries, each containing `name`, `description`
            (truncated to 200 chars), and `parameter_count`. Returns a
            structured JSON error if the file is missing or unparseable.
        """
        from pathlib import Path
        import yaml  # type: ignore[import-untyped]

        path = Path(yaml_path).expanduser()
        if not path.is_file():
            return json.dumps({"ok": False, "error": f"File not found: {yaml_path}"})

        try:
            data: Any = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            return json.dumps({"ok": False, "error": f"YAML parse error: {exc}"})

        # Tool files may be a flat dict {tool_name: {...}} OR wrapped {tools: {...}}
        tools_dict: dict[str, Any] = data.get("tools", data) if isinstance(data, dict) else {}
        inventory: list[dict[str, Any]] = []
        for name, spec in tools_dict.items():
            if not isinstance(spec, dict):
                continue
            description = (spec.get("description") or "").strip()
            if len(description) > 200:
                description = description[:197] + "..."
            params = spec.get("parameters") or []
            inventory.append({
                "name": name,
                "description": description,
                "parameter_count": len(params) if isinstance(params, list) else 0,
            })
        return json.dumps({"ok": True, "path": str(path), "tools": inventory})
    ```

    **Import note:** `yaml` and `pathlib.Path` can be lazily imported inside the function (`yaml` is already a project dep per `agents/config.py:14`). Alternatively add them to the module-level imports — the executor chooses based on linter preference. Running `uv run ruff check` will surface any issue.

    **After adding both methods:** Update the module docstring (lines 1-6) final count if not already updated in Task 1. Then run:

    ```bash
    uv run ruff check agents/tools/ibmi_cli.py
    uv run mypy agents/tools/ibmi_cli.py --config-file pyproject.toml
    docker compose restart agentos-api   # CLAUDE.md rule #2 after Python changes
    ```

    Restart Docker is required by CLAUDE.md because uvicorn reload is unreliable for new methods on existing toolkit classes.

    Finally, run a smoke test to prove all 4 new capabilities are wired:
    ```bash
    uv run python -c "
    from agents.tools.ibmi_cli import IBMiCLITools
    t = IBMiCLITools()
    assert callable(t.run_cl), 'run_cl missing'
    assert callable(t.discover_services), 'discover_services missing'
    assert callable(t.list_tools), 'list_tools missing'
    assert t.system is None, 'system default should be None'
    # Prove list_tools does not explode on missing file
    import json
    out = t.list_tools('/definitely/not/a/real/path.yaml')
    data = json.loads(out)
    assert data['ok'] is False, 'list_tools should return ok=False on missing file'
    print('OK')
    "
    ```
  </action>
  <verify>
    <automated>grep -n 'def discover_services' agents/tools/ibmi_cli.py && grep -n 'def list_tools' agents/tools/ibmi_cli.py && uv run ruff check agents/tools/ibmi_cli.py && uv run mypy agents/tools/ibmi_cli.py --config-file pyproject.toml && uv run python -c "from agents.tools.ibmi_cli import IBMiCLITools; t = IBMiCLITools(); assert callable(t.discover_services) and callable(t.list_tools); import json; data = json.loads(t.list_tools('/nope.yaml')); assert data['ok'] is False"</automated>
  </verify>
  <acceptance_criteria>
    - `grep -n 'def discover_services' agents/tools/ibmi_cli.py` exits 0
    - `grep -n 'def list_tools' agents/tools/ibmi_cli.py` exits 0
    - `grep -n 'QSYS2.SERVICES_INFO' agents/tools/ibmi_cli.py` exits 0 (discover_services uses the documented view)
    - `grep -nE "f['\"].*SELECT.*SERVICES_INFO" agents/tools/ibmi_cli.py` exits 1 (no f-string SQL)
    - `grep -n 'self\.discover_services' agents/tools/ibmi_cli.py` exits 0 (registered in constructor tools list)
    - `grep -n 'self\.list_tools' agents/tools/ibmi_cli.py` exits 0 (registered in constructor tools list)
    - `uv run ruff check agents/tools/ibmi_cli.py` exits 0
    - `uv run mypy agents/tools/ibmi_cli.py --config-file pyproject.toml` exits 0
    - `uv run python -c "from agents.tools.ibmi_cli import IBMiCLITools; t = IBMiCLITools(); assert len([name for name in dir(t) if not name.startswith('_') and callable(getattr(t, name))]) >= 11"` exits 0 (at least 11 public callable methods — 7 existing + 4 new, possibly + helpers)
    - `uv run python -c "from agents.tools.ibmi_cli import IBMiCLITools; import json; assert json.loads(IBMiCLITools().list_tools('/nope.yaml'))['ok'] is False"` exits 0 (graceful error on missing file)
    - `docker compose ps agentos-api | grep -i 'up\|running'` exits 0 (container restarted successfully after code change)
  </acceptance_criteria>
  <done>
    `discover_services` and `list_tools` methods implemented, registered in constructor tools list, ruff/mypy clean, docker restarted. All 4 SHELL requirements (01, 02, 03, 04) covered. Backward compat preserved — existing 7 primitives unchanged in behavior.
  </done>
</task>

</tasks>

<threat_model>
## Trust Boundaries

| Boundary | Description |
|----------|-------------|
| Agent -> `ibmi` CLI subprocess | Structured args must not allow shell injection; read-only posture enforced structurally where possible |
| Agent -> QCMDEXC stored procedure | If fallback path, CL command must be bound as parameter, never f-string interpolated |
| Agent -> YAML tool file | File read must not evaluate arbitrary code (yaml.safe_load only) |

## STRIDE Threat Register

| Threat ID | Category | Component | Disposition | Mitigation Plan |
|-----------|----------|-----------|-------------|-----------------|
| T-04-02-01 | Tampering | `run_cl(command)` subprocess call | mitigate | `subprocess.run([IBMI_CLI, "cl", command, ...], shell=False)` — list-of-args, explicit `shell=False`. Grep check `grep -nE 'shell=True' agents/tools/ibmi_cli.py` exits 1. |
| T-04-02-02 | Tampering | `run_cl` QCMDEXC fallback SQL injection | mitigate | `CALL QSYS2.QCMDEXC(:cl_command)` with `--param cl_command={command}` binding. NO f-string SQL. Grep check `grep -nE "f['\"].*QCMDEXC" agents/tools/ibmi_cli.py` exits 1. |
| T-04-02-03 | Tampering | `discover_services` category filter injection | mitigate | `WHERE SERVICE_CATEGORY = :cat` with bound parameter. NO f-string. Grep check `grep -nE "f['\"].*SERVICES_INFO" agents/tools/ibmi_cli.py` exits 1. |
| T-04-02-04 | Elevation of Privilege | `run_cl` bypassing confirmation gate | mitigate | `requires_confirmation_tools=["run_sql", "run_cl"]` added in Task 1. Agno surfaces the command to the user before execution. |
| T-04-02-05 | Information Disclosure | `list_tools` evaluating untrusted YAML | mitigate | `yaml.safe_load` only (no `yaml.load`). Grep check `grep -n 'yaml.load' agents/tools/ibmi_cli.py` exits 1. |
| T-04-02-06 | Denial of Service | `run_cl`/`run_sql` runaway output | accept | `IBMI_CLI_TIMEOUT=120s` bounds wall-clock; stdout size bounds are a v1.2+ hardening item per PITFALLS.md. Accepted for R&D phase. |
| T-04-02-07 | Denial of Service | `list_tools` parsing giant YAML | accept | User-triggered only; no automatic recursion; r&d phase accepts the risk. |
</threat_model>

<verification>
- All 3 tasks complete in order (Task 1 updates constructor and `_run_cli`; Tasks 2+3 add methods)
- `ruff check` and `mypy` pass on `agents/tools/ibmi_cli.py` after each task
- `docker compose restart agentos-api` succeeds after Task 3
- Grep checks prove: zero `shell=True`, zero f-string SQL construction, zero `yaml.load`
- `IBMiCLITools()` instantiates with backward-compatible defaults (no required new args)
- `IBMiCLITools(system="dev")` sets the system attribute used by `_run_cli`
- `IBMiCLITools().list_tools("/nope")` returns structured `ok=False` JSON, not an exception
</verification>

<success_criteria>
1. SHELL-01: `run_cl(command)` method exists with read-only structural default (either native `ibmi cl` or parameterized QCMDEXC fallback based on Q1)
2. SHELL-02: `discover_services(...)` method queries QSYS2.SERVICES_INFO with parameterized filters
3. SHELL-03: `list_tools(yaml_path)` reads a YAML tool file and returns its inventory as JSON
4. SHELL-04: `--system <name>` flag supported via constructor kwarg + `IBMI_SYSTEM` env fallback; TODO at `ibmi_cli.py:70` gone
5. Subprocess security: zero `shell=True`, zero f-string SQL, list-of-args only
6. `ruff check` and `mypy` pass
7. `docker compose restart agentos-api` succeeds
8. Backward compat: existing 7 primitives unchanged; existing callers (`agents/agent_builder.py`) still work
</success_criteria>

<output>
After completion, create `.planning/phases/04-cli-system-health-rd/04-02-ibmishell-expansion-SUMMARY.md` documenting:
- Which Q1 case (A or B) was implemented and why
- Final method count (should be 11)
- Any CLI-param edge cases discovered (e.g. `--param` not supported)
- Grep-verifiable security checks that passed
- Git commit touching `agents/tools/ibmi_cli.py`
</output>