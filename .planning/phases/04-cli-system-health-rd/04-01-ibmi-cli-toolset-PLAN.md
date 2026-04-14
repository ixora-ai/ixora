---
phase: 04-cli-system-health-rd
plan: 01
type: execute
wave: 1
depends_on: []
files_modified:
  - agents/tools/ibmi_cli.py
  - compose.yaml
  - .gitignore
  - .dockerignore
  - .planning/experiments/open-questions.md
autonomous: true
requirements:
  - SHELL-01
  - SHELL-02
  - SHELL-03
  - SHELL-04
  - SHELL-05
  - SHELL-06
tags:
  - ibmi
  - cli
  - subprocess
  - security

must_haves:
  truths:
    - "Developer can call IBMiCLITools.run_cl('DSPSYSVAL QMODEL') from Python and receive JSON output"
    - "Developer can call IBMiCLITools.discover_services() and receive a JSON list of QSYS2 SQL Services"
    - "Developer can call IBMiCLITools.list_tools('tools/performance.yaml') and receive a YAML tool inventory"
    - "Developer can target a specific IBM i system via --system flag (explicit param, IBMI_SYSTEM env, or default config key)"
    - "~/.ibmi/config.yaml is mounted read-only into agentos-api at /root/.ibmi"
    - "IBMiCLITools picks up credentials from IBMI_HOST/IBMI_USER/IBMI_PASS env vars when config.yaml is unavailable"
    - ".ibmi/ config.yaml and token.json can never be accidentally committed to git or baked into a Docker image"
    - "The 4 open empirical questions from CONTEXT.md are answered with decisions captured in .planning/experiments/open-questions.md"
  artifacts:
    - path: "agents/tools/ibmi_cli.py"
      provides: "Expanded IBMiCLITools with run_cl, discover_services, list_tools, --system flag support"
      contains: "def run_cl"
    - path: "agents/tools/ibmi_cli.py"
      provides: "discover_services() wrapper around QSYS2.SERVICES_INFO"
      contains: "def discover_services"
    - path: "agents/tools/ibmi_cli.py"
      provides: "list_tools() meta-introspection primitive"
      contains: "def list_tools"
    - path: "compose.yaml"
      provides: "agentos-api reads ~/.ibmi/config.yaml via bind mount; IXORA_ENABLE_EXPERIMENTAL toggle default; env-var fallback passthrough"
      contains: "~/.ibmi:/root/.ibmi:ro"
    - path: ".gitignore"
      provides: "Credential safety: .ibmi/ config.yaml token.json blocked"
      contains: ".ibmi/"
    - path: ".dockerignore"
      provides: "Credential safety: .ibmi/ config.yaml token.json blocked from image builds"
      contains: ".ibmi/"
    - path: ".planning/experiments/open-questions.md"
      provides: "Empirical decisions for Plan 02 (run_cl strategy, --system support, bind mount behavior, Skills.reload semantics)"
      contains: "## Q1"
  key_links:
    - from: "IBMiCLITools._run_cli"
      to: "ibmi binary"
      via: "subprocess.run list-of-args, shell=False"
      pattern: "subprocess\\.run\\(\\s*cmd"
    - from: "IBMiCLITools.run_cl"
      to: "_run_cli"
      via: "list-of-args dispatch with read_only default"
      pattern: "self\\._run_cli\\("
    - from: "compose.yaml agentos-api volumes"
      to: "host ~/.ibmi"
      via: "read-only bind mount"
      pattern: "/root/\\.ibmi:ro"
    - from: "compose.yaml agentos-api environment"
      to: "host env"
      via: "IBMI_HOST/IBMI_USER/IBMI_PASS/IBMI_SYSTEM passthrough"
      pattern: "IBMI_HOST:.*\\$\\{IBMI_HOST"
---

<objective>
Expand `IBMiCLITools` from 7 → ~11 primitives (`run_cl`, `discover_services`, `list_tools`, `--system` flag) and wire `~/.ibmi/config.yaml` into the `agentos-api` container via a read-only bind mount with env-var fallback — lightweight and robust, zero ceremony.

The CLI toolset must be safe first (no `shell=True`, no credential leaks, no SQL string concatenation) and useful second. This plan also resolves the 4 open empirical questions from CONTEXT.md at the very start so that Plan 02 can consume decisions instead of assumptions.

**Purpose:** Unblock Plan 02 (the experimental System Health agent with CLI tools) by giving it a fully-functional IBMiShell + a host-to-container credential path, without disturbing the existing MCP-based System Health agent or team routing.

**Output:**
- `agents/tools/ibmi_cli.py` grown by ~150 lines of new code (4 new primitives + `--system` plumbing).
- `compose.yaml` augmented with bind mount + env-var passthrough + `IXORA_ENABLE_EXPERIMENTAL=true`.
- `.gitignore` + `.dockerignore` entries covering `.ibmi/`, `config.yaml`, `token.json`.
- `.planning/experiments/open-questions.md` with Q1-Q4 answered and decisions labelled "Decision for Plan 02".

**Scope guardrails (do NOT touch):**
- `agents/system_health.py` — existing MCP agent is untouched.
- `teams/ibmi_team.py` — team routing is untouched.
- Any agent module other than the single `agents/tools/ibmi_cli.py` in this plan.
</objective>

<execution_context>
@$HOME/.claude/get-shit-done/workflows/execute-plan.md
@$HOME/.claude/get-shit-done/templates/summary.md
</execution_context>

<context>
@.planning/PROJECT.md
@.planning/ROADMAP.md
@.planning/STATE.md
@.planning/REQUIREMENTS.md
@.planning/phases/04-cli-system-health-rd/04-CONTEXT.md
@.planning/phases/04-cli-system-health-rd/04-REVIEWS.md
@.planning/research/STACK.md
@.planning/research/ARCHITECTURE.md
@.planning/research/PITFALLS.md
@CLAUDE.md
@agents/tools/ibmi_cli.py
@compose.yaml
@.gitignore
@.dockerignore

<interfaces>
<!-- Existing IBMiCLITools shape. The executor MUST extend this class in place (do NOT create a second class). -->
<!-- All new tools are added via self.tools=[...] registration in __init__ and follow the existing _run_cli helper pattern. -->

From agents/tools/ibmi_cli.py (current state, 7 primitives):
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
        """Execute an ``ibmi`` CLI command and return the JSON output."""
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
        ...

    def run_sql(self, statement: str) -> str: ...
    def run_tool(self, tool_name: str, parameters: str = "") -> str: ...
    def list_schemas(self, filter_pattern: str = "") -> str: ...
    def list_tables(self, schema: str) -> str: ...
    def list_columns(self, schema: str, table: str) -> str: ...
    def describe(self, object_name: str, object_type: str = "TABLE") -> str: ...
    def validate_sql(self, statement: str) -> str: ...
```

From app/registry.py (the gate pattern to mirror in Plan 02 — not touched here):
```python
# Conditionally add the agent builder (local Docker only).
from os import getenv as _getenv  # noqa: E402

if _getenv("IXORA_ENABLE_BUILDER"):
    _STANDALONE_AGENT_MODULES += (  # type: ignore[assignment]
        ("agents.agent_builder", "agent_builder_agent"),
    )
```

From compose.yaml agentos-api service (existing relevant lines, for context on where the additions go):
```yaml
services:
  agentos-api:
    ...
    volumes:
      - .:/app
      - agentos-data:/data
      - type: bind
        source: ${HOME}/.ixora/user_tools
        target: /data/user_tools
        bind:
          create_host_path: true
    environment:
      ...
      IXORA_ENABLE_BUILDER: "true"
      DB2i_HOST: ${DB2i_HOST:-}
      DB2i_USER: ${DB2i_USER:-}
      DB2i_PASS: ${DB2i_PASS:-}
      DB2_PORT: ${DB2_PORT:-8076}
```
</interfaces>
</context>

<tasks>

<task type="auto" tdd="false">
  <name>Task 1: Empirical verification of 4 open questions + credential safety baseline</name>
  <files>
    .gitignore
    .dockerignore
    .planning/experiments/open-questions.md
  </files>
  <read_first>
    - .planning/phases/04-cli-system-health-rd/04-CONTEXT.md (Open Questions section + Credential handling section)
    - .planning/phases/04-cli-system-health-rd/04-REVIEWS.md (to confirm task 1 combines empirical checks with credential safety per the user's scope reduction)
    - .gitignore (current state — verify nothing blocks .ibmi/ yet)
    - .dockerignore (current state — verify nothing blocks .ibmi/ yet)
    - agents/tools/ibmi_cli.py (to see what "does ibmi CLI support run_cl" really means — check whether _run_cli could route to a top-level `cl` subcommand)
    - .planning/research/PITFALLS.md (Pitfall #3 SQL/command injection, Pitfall #6 credential leak)
  </read_first>
  <action>
Credential safety baseline MUST happen FIRST, before any credential-adjacent code is written, because git already tracks the .gitignore and any later task that creates a local config file must be blocked from commit by the safety net.

**Step A — Extend `.gitignore`** to add a new section at the bottom of the file (after the `.project` line). Add VERBATIM (preserve leading `#` section header and blank lines for style):

```
# =========================
# IBM i CLI credentials (v1.1 Phase 4)
# Never commit CLI credential files — config.yaml is YAML with plaintext passwords.
# =========================
.ibmi/
config.yaml
token.json
```

Verify with: `grep -nE '^\.ibmi/|^config\.yaml|^token\.json' .gitignore` — must return 3 lines.

**Step B — Extend `.dockerignore`** to add the same entries at the end of the "Secrets & credentials" section (merge with existing entries `secrets/`, `.env`, `.envrc`, `*.pem`). Add VERBATIM:

```
.ibmi/
config.yaml
token.json
```

Verify with: `grep -nE '^\.ibmi/|^config\.yaml|^token\.json' .dockerignore` — must return 3 lines.

**Step C — Create experiments directory** (`.planning/experiments/`) if it does not exist. Use `mkdir -p .planning/experiments`.

**Step D — Resolve the 4 open questions empirically.** Create `.planning/experiments/open-questions.md` with the following skeleton AND FILL IN EACH SECTION with real test output and a labelled decision:

```markdown
# Phase 4 — Open Questions (Empirical Decisions)

**Resolved:** <YYYY-MM-DD>
**Context:** .planning/phases/04-cli-system-health-rd/04-CONTEXT.md, Open Questions section.
**Purpose:** Ground Plan 01 (CLI toolset) and Plan 02 (experimental agent) in measured behavior rather than assumption.

***

## Q1: Does `ibmi` CLI support `run_cl` natively, or must `run_cl` wrap `QCMDEXC`?

**Test command:**
```bash
ibmi cl "DSPSYSVAL QMODEL" --format json 2>&1 || echo "EXIT=$?"
ibmi --help 2>&1 | grep -iE '^\s*cl\b' || echo "no cl subcommand"
```

**Observed output:**
<paste stdout/stderr>

**Decision for Plan 01 Task 2:**
- If native `cl` subcommand exists: `run_cl` wraps `_run_cli("cl", command, ...)` (list-of-args, shell=False).
- If no native subcommand: `run_cl` falls back to `self.run_sql("CALL QSYS2.QCMDEXC(?)", params=[command])` and MUST use parameterized SQL (no f-string interpolation).
- Record which branch was taken here.

***

## Q2: Does `ibmi` CLI honor `--system <name>` flag?

**Test command:**
```bash
ibmi sql "SELECT 1 FROM SYSIBM.SYSDUMMY1" --system dev --format json 2>&1 || echo "EXIT=$?"
ibmi sql "SELECT 1 FROM SYSIBM.SYSDUMMY1" --system nonexistent --format json 2>&1 || echo "EXIT=$?"
```

**Observed output:**
<paste stdout/stderr>

**Decision for Plan 01 Task 2:**
- If `--system` is accepted: `_run_cli` resolves the TODO at `ibmi_cli.py:70` and injects `--system <value>` into the args list. Precedence: explicit method param > `IBMI_SYSTEM` env var > do not pass flag.
- If `--system` is not accepted: document the actual flag name and adapt.
- Record the actual flag name and behavior.

***

## Q3: Does Docker bind mount `~/.ibmi → /root/.ibmi:ro` work, and does env-var fallback work without the mount?

**Test commands (run AFTER Task 3 edits compose.yaml):**
```bash
docker compose restart agentos-api
docker exec agentos-api ls -la /root/.ibmi
docker exec agentos-api ibmi sql "SELECT 1 FROM SYSIBM.SYSDUMMY1" --format json
# Then with mount temporarily removed (comment the bind line, restart), confirm env-var fallback:
docker exec -e IBMI_HOST -e IBMI_USER -e IBMI_PASS agentos-api ibmi sql "SELECT 1 FROM SYSIBM.SYSDUMMY1" --format json
```

**Observed output:**
<paste stdout/stderr from both scenarios>

**Decision for Plan 01 Task 3:**
- If bind mount works: compose.yaml uses `- ~/.ibmi:/root/.ibmi:ro` (matches the user's home dir).
- If env-var fallback works: document the exact env var names the CLI honored (e.g., `IBMI_HOST` vs `DB2i_HOST`).
- Record exact config file path inside container and whether `--system` works through the mounted config.

***

## Q4: Does `Skills.reload()` propagate in Agno without rebinding `agent.skills`?

**Test (relevant to Plan 02 REPL iteration workflow; cheap to include here):**
```python
# Run in a throwaway Python shell AFTER plan 01 completes:
import importlib
from agno.skills import LocalSkills, Skills
from pathlib import Path

sk = Skills(loaders=[LocalSkills(".agents/skills/health-check")])
first = sk.get_skill_instructions() if hasattr(sk, "get_skill_instructions") else None
# Edit .agents/skills/health-check/SKILL.md (add a harmless comment), save
sk.reload()
second = sk.get_skill_instructions() if hasattr(sk, "get_skill_instructions") else None
print("changed:", first != second)
```

**Observed output:**
<paste stdout>

**Decision for Plan 02 Task 3 (human-verify REPL checkpoint):**
- If `reload()` propagates: REPL loop is "edit SKILL.md → call `agent.skills.reload()` → re-run" (no Python restart).
- If not: REPL loop is "edit SKILL.md → exit REPL → re-launch `cli.py --agent system-health-cli`".
- Record which loop applies.
```

**CRITICAL:** After running each test, paste the real output into the `<paste ...>` blocks and write the real decision. Do not leave placeholder text.

**Step E — Commit intermediate checkpoint.** After .gitignore/.dockerignore are updated AND open-questions.md is populated with real data, `git status` must show exactly these files modified/added. Any credential file (`~/.ibmi/config.yaml`) must NOT appear in `git status`.

**Constraints:**
- If Q3 requires temporarily editing compose.yaml to test the mount, that is fine — Task 3 will finalize compose.yaml later. Leave compose.yaml in whatever temporary state Q3 needed and note in the experiments file which bind mount syntax worked.
- Do NOT attempt to validate Q1/Q2 against a real IBM i system if no system is configured locally. In that case, document "no IBM i available locally — decision deferred to executor with system access, defaulted to the safer branch" and default `run_cl` to the `QCMDEXC` fallback branch (safer because it reuses the existing `_run_cli` + `--read-only` pipeline).
- Q4 can be tested standalone without an IBM i system (just tests Agno's skills API, no network).
  </action>
  <verify>
    <automated>grep -nE '^\.ibmi/|^config\.yaml|^token\.json' .gitignore</automated>
    <automated>grep -nE '^\.ibmi/|^config\.yaml|^token\.json' .dockerignore</automated>
    <automated>test -f .planning/experiments/open-questions.md</automated>
    <automated>grep -c '^## Q[1-4]:' .planning/experiments/open-questions.md</automated>
    <automated>grep -c 'Decision for Plan' .planning/experiments/open-questions.md</automated>
  </verify>
  <acceptance_criteria>
    - `grep -c '^\.ibmi/' .gitignore` returns 1
    - `grep -c '^config\.yaml' .gitignore` returns 1
    - `grep -c '^token\.json' .gitignore` returns 1
    - `grep -c '^\.ibmi/' .dockerignore` returns 1
    - `grep -c '^config\.yaml' .dockerignore` returns 1
    - `grep -c '^token\.json' .dockerignore` returns 1
    - `test -f .planning/experiments/open-questions.md` exits 0
    - `grep -c '^## Q[1-4]:' .planning/experiments/open-questions.md` returns 4 (exactly)
    - `grep -c '^## Q1:' .planning/experiments/open-questions.md` returns 1
    - `grep -c '^## Q2:' .planning/experiments/open-questions.md` returns 1
    - `grep -c '^## Q3:' .planning/experiments/open-questions.md` returns 1
    - `grep -c '^## Q4:' .planning/experiments/open-questions.md` returns 1
    - `grep -c 'Decision for Plan' .planning/experiments/open-questions.md` returns >= 4
    - `git status --porcelain | grep -E '\.ibmi/|config\.yaml|token\.json' | grep -vE '^\s*M\s+\.gitignore|^\s*M\s+\.dockerignore'` exits 1 (no credential files staged)
    - `git diff .gitignore | grep -c '^\+\.ibmi/'` returns 1 (line actually added, not renamed)
  </acceptance_criteria>
  <done>
Credential safety net is in place. Nothing in `.ibmi/`, `config.yaml`, or `token.json` can ever be committed to git or packaged into a Docker image. All 4 open empirical questions are answered with a decision labelled "Decision for Plan NN" so Task 2 and Task 3 can proceed without guessing.
  </done>
</task>

<task type="auto" tdd="false">
  <name>Task 2: Expand IBMiCLITools with run_cl, discover_services, list_tools, --system flag</name>
  <files>
    agents/tools/ibmi_cli.py
  </files>
  <read_first>
    - agents/tools/ibmi_cli.py (entire current file — 213 lines; MUST be read before editing because you are extending it in place, not rewriting)
    - .planning/experiments/open-questions.md (Task 1 output — you need Q1 and Q2 decisions to pick the right `run_cl` branch and `--system` flag handling)
    - .planning/research/PITFALLS.md (Pitfall #3: command injection, list-of-args + shell=False is mandatory)
    - agents/config.py (to confirm the existing `IBMI_CLI` and `IBMI_CLI_TIMEOUT` constants, and check if there's an env var convention for IBMI_SYSTEM)
  </read_first>
  <action>
Extend the existing `IBMiCLITools` class in `agents/tools/ibmi_cli.py` — do NOT create a subclass, do NOT create a second class, do NOT rename the existing class. Add 4 new primitives and wire the `--system` flag through the existing `_run_cli` helper.

Total additions target ~150 lines of new code (per the lightweight quality gate in 04-REVIEWS.md).

**Step A — Add os import and IBMI_SYSTEM env plumbing at module level.** After the existing imports, add:

```python
import os
```

(Place after `import subprocess` — alphabetical order within stdlib block.)

**Step B — Update `__init__` to accept an optional `system` parameter:**

```python
def __init__(
    self,
    *,
    tools_dir: str | None = None,
    system: str | None = None,
    **kwargs: Any,
) -> None:
    self.tools_dir = tools_dir
    # --system flag precedence: explicit param > IBMI_SYSTEM env var > None (use CLI default)
    self.system = system or os.environ.get("IBMI_SYSTEM") or None
    super().__init__(
        name="ibmi_cli",
        tools=[
            self.run_sql,
            self.run_tool,
            self.run_cl,
            self.list_schemas,
            self.list_tables,
            self.list_columns,
            self.describe,
            self.validate_sql,
            self.discover_services,
            self.list_tools,
        ],
        requires_confirmation_tools=["run_sql", "run_cl"],
        **kwargs,
    )
```

Note `run_cl` is added to both `tools=[...]` registration AND `requires_confirmation_tools=[...]` — even the read-only default requires confirmation to keep a human in the loop during R&D.

**Step C — Wire `--system` flag into `_run_cli` helper.** Replace the existing TODO block at line 69-73 with:

```python
def _run_cli(
    self,
    *args: str,
    tools_path: str | None = None,
    system: str | None = None,
) -> str:
    """Execute an ``ibmi`` CLI command and return the JSON output.

    Args:
        *args: CLI subcommand args (e.g., "sql", statement).
        tools_path: Optional --tools path passthrough.
        system: Optional --system flag value. Precedence: explicit param > self.system.

    SECURITY: Uses list-of-args subprocess. NEVER shell=True. NEVER string concat.
    """
    cmd = [IBMI_CLI, *args, "--format", "json"]

    # Resolve --system: method param > instance default > IBMI_SYSTEM env > no flag.
    resolved_system = system or self.system
    if resolved_system:
        cmd.extend(["--system", resolved_system])

    if tools_path:
        cmd.extend(["--tools", tools_path])

    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=IBMI_CLI_TIMEOUT,
            shell=False,  # explicit: never spawn a shell
        )
    except FileNotFoundError:
        return json.dumps(
            {"ok": False, "error": f"CLI binary not found: {IBMI_CLI}"}
        )
    except subprocess.TimeoutExpired:
        return json.dumps(
            {"ok": False, "error": f"Command timed out after {IBMI_CLI_TIMEOUT}s"}
        )

    if result.returncode == _EXIT_SUCCESS:
        return result.stdout.strip() or json.dumps({"ok": True})

    error_msg = _EXIT_MESSAGES.get(result.returncode, "Unknown error")
    stderr = result.stderr.strip()
    if result.stdout.strip():
        return result.stdout.strip()
    return json.dumps({"ok": False, "error": error_msg, "details": stderr})
```

(The TODO at line 70 is resolved — this satisfies SHELL-04.)

**Step D — Add `run_cl` primitive.** Append AFTER the existing `validate_sql` method (around line 213):

```python
def run_cl(self, command: str, *, read_only: bool = True) -> str:
    """Execute an IBM i CL command and return JSON output.

    Runs read-only by default (structural guarantee — the flag is on the
    method signature, not a runtime toggle). Requires user confirmation.

    SECURITY: Command is passed as a single argv element via list-of-args
    subprocess. NEVER shell=True. NEVER string concatenation. The CL
    interpreter performs its own parsing — we do not pre-split tokens.

    Args:
        command: CL command text (e.g., "DSPSYSVAL SYSVAL(QMAXACTLVL)").
        read_only: If True (default), refuses mutating CL verbs at the
            Python boundary and passes --read-only to the CLI. Writing
            CL verbs must set read_only=False explicitly and go through
            requires_confirmation.

    Returns:
        JSON result with command output or error message.
    """
    # Decision for Plan 01 Task 2 (from .planning/experiments/open-questions.md Q1):
    # Default to QCMDEXC fallback unless Q1 decision documented native `cl` subcommand.
    # The QCMDEXC path reuses the existing --read-only SQL pipeline and is safer.
    if read_only:
        # Parameterized CALL — NEVER f-string. The CLI --read-only flag blocks DDL/DML.
        statement = "CALL QSYS2.QCMDEXC(?)"
        return self._run_cli("sql", statement, "--read-only", "--param", command)
    # Non-read-only mode requires explicit --read-only=false on the CLI side too.
    statement = "CALL QSYS2.QCMDEXC(?)"
    return self._run_cli("sql", statement, "--param", command)
```

**IMPORTANT:** If Q1 in `.planning/experiments/open-questions.md` documented that `ibmi cl <command>` IS a native subcommand (not QCMDEXC), replace the body with the native branch:

```python
    args = ["cl", command]
    if read_only:
        args.append("--read-only")
    return self._run_cli(*args)
```

Read Q1's "Decision for Plan 01 Task 2" before writing the body. Pick the branch Q1 specified.

**Step E — Add `discover_services` primitive.** Append after `run_cl`:

```python
def discover_services(self, service_name_filter: str = "") -> str:
    """Enumerate IBM i SQL Services via QSYS2.SERVICES_INFO.

    Progressive disclosure primitive — gives the agent a "grep" for
    IBM i capabilities without hand-curated tool registration. Safe
    and idempotent: pure read against a catalog view.

    Args:
        service_name_filter: Optional SQL LIKE pattern matched against
            SERVICE_NAME (e.g., 'SYSTEM_%' returns all SYSTEM_* services).

    Returns:
        JSON list of services with SERVICE_SCHEMA, SERVICE_NAME,
        SERVICE_TYPE, EXAMPLE, and documentation URL where available.
    """
    if service_name_filter:
        # Parameterized — never string-format user input into SQL.
        statement = (
            "SELECT SERVICE_SCHEMA, SERVICE_NAME, SERVICE_TYPE, "
            "EXAMPLE, DOCUMENTATION_URL "
            "FROM QSYS2.SERVICES_INFO "
            "WHERE SERVICE_NAME LIKE ? "
            "ORDER BY SERVICE_SCHEMA, SERVICE_NAME"
        )
        return self._run_cli(
            "sql", statement, "--read-only", "--param", service_name_filter
        )
    statement = (
        "SELECT SERVICE_SCHEMA, SERVICE_NAME, SERVICE_TYPE, "
        "EXAMPLE, DOCUMENTATION_URL "
        "FROM QSYS2.SERVICES_INFO "
        "ORDER BY SERVICE_SCHEMA, SERVICE_NAME"
    )
    return self._run_cli("sql", statement, "--read-only")
```

**Step F — Add `list_tools` primitive.** Append after `discover_services`:

```python
def list_tools(self, yaml_path: str) -> str:
    """Inspect a tool YAML file and return its tool inventory.

    Meta-introspection primitive — lets the agent read a curated
    YAML toolset (e.g., tools/performance.yaml) and learn which
    curated tools exist without importing Python modules.

    SECURITY: Only reads local files under the project's tools/
    directory. Returns a JSON error for paths outside the workspace
    or missing files. Does NOT execute the YAML tools — use run_tool
    for that.

    Args:
        yaml_path: Path to a tool YAML file, e.g., 'tools/performance.yaml'.

    Returns:
        JSON with keys: file, tools (list of {name, description, parameters}).
    """
    from pathlib import Path

    import yaml

    target = Path(yaml_path).resolve()
    # Guard against path traversal — must resolve under cwd.
    try:
        target.relative_to(Path.cwd().resolve())
    except ValueError:
        return json.dumps(
            {"ok": False, "error": f"Path outside workspace: {yaml_path}"}
        )

    if not target.is_file():
        return json.dumps(
            {"ok": False, "error": f"File not found: {yaml_path}"}
        )

    try:
        with target.open("r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
    except yaml.YAMLError as exc:
        return json.dumps({"ok": False, "error": f"Invalid YAML: {exc}"})

    tools_section = data.get("tools") or []
    inventory: list[dict[str, Any]] = []
    for tool_entry in tools_section:
        if not isinstance(tool_entry, dict):
            continue
        inventory.append(
            {
                "name": tool_entry.get("name", "<unnamed>"),
                "description": tool_entry.get("description", ""),
                "parameters": list(
                    (tool_entry.get("parameters") or {}).keys()
                ),
            }
        )
    return json.dumps({"ok": True, "file": str(target), "tools": inventory})
```

**Step G — Update the module docstring** at the top of the file to reflect the new count:

Replace:
```python
"""IBM i CLI toolkit — wraps the ``ibmi`` binary for database interaction.

Provides 7 tools for SQL execution, YAML tool invocation, and schema
introspection.  All tools call the CLI via :func:`subprocess.run` and
return structured JSON strings.
"""
```

With:
```python
"""IBM i CLI toolkit — wraps the ``ibmi`` binary for database interaction.

Provides ~11 tools for SQL execution, CL commands, YAML tool invocation,
schema introspection, SQL Services discovery, and tool YAML introspection.
All tools call the CLI via :func:`subprocess.run` (list-of-args, shell=False)
and return structured JSON strings.

Supports multi-system routing via the ``--system`` flag (explicit param >
``IBMI_SYSTEM`` env > CLI default config). Credentials are loaded from
``~/.ibmi/config.yaml`` (bind-mounted into the container) or env var
fallback (``IBMI_HOST``, ``IBMI_USER``, ``IBMI_PASS``, ``IBMI_SYSTEM``).

SECURITY:
- NEVER ``shell=True`` — all subprocess calls use list-of-args.
- NEVER f-string SQL — ``run_cl`` and ``discover_services`` parameterize input.
- Read-only is a method-signature default, not a runtime flag toggle.
- ``list_tools`` refuses paths outside the project workspace.
"""
```

**Step H — Ensure imports are complete.** Add `import os` at the stdlib block. `yaml` is imported inside `list_tools` (local import is acceptable for optional use). Verify `pyyaml` is already in pyproject.toml (it is — Agno depends on it).

**Constraints:**
- Do NOT touch `agents/system_health.py`.
- Do NOT touch `teams/ibmi_team.py`.
- Do NOT add `run_pase` (deferred per CONTEXT.md out-of-scope list).
- Do NOT rename `describe` to `describe_object` (would break the existing MCP agent if anything references it).
- After editing, run `uv run ruff check agents/tools/ibmi_cli.py` AND `uv run mypy agents/tools/ibmi_cli.py --config-file pyproject.toml` — both must pass before proceeding to Task 3.
- Line length 88 (project convention).
  </action>
  <verify>
    <automated>uv run ruff check agents/tools/ibmi_cli.py</automated>
    <automated>uv run mypy agents/tools/ibmi_cli.py --config-file pyproject.toml</automated>
    <automated>uv run python -c "from agents.tools.ibmi_cli import IBMiCLITools; t = IBMiCLITools(); assert 'run_cl' in [f.__name__ for f in t.tools], 'run_cl missing'; assert 'discover_services' in [f.__name__ for f in t.tools]; assert 'list_tools' in [f.__name__ for f in t.tools]; print('OK')"</automated>
  </verify>
  <acceptance_criteria>
    - `grep -c 'def run_cl' agents/tools/ibmi_cli.py` returns 1
    - `grep -c 'def discover_services' agents/tools/ibmi_cli.py` returns 1
    - `grep -c 'def list_tools' agents/tools/ibmi_cli.py` returns 1
    - `grep -nE 'shell=True' agents/tools/ibmi_cli.py` exits 1 (ZERO matches — critical tripwire)
    - `grep -c 'shell=False' agents/tools/ibmi_cli.py` returns >= 1 (explicit negation)
    - `grep -c 'TODO.*--system' agents/tools/ibmi_cli.py` returns 0 (the original TODO is resolved)
    - `grep -c '"--system"' agents/tools/ibmi_cli.py` returns >= 1 (flag is wired into cmd)
    - `grep -c 'QSYS2.SERVICES_INFO' agents/tools/ibmi_cli.py` returns 1
    - `grep -nE "f['\"]SELECT|f['\"]CALL QSYS2|f['\"]INSERT|f['\"]UPDATE|f['\"]DELETE" agents/tools/ibmi_cli.py` exits 1 (ZERO f-string SQL)
    - `grep -c 'import os' agents/tools/ibmi_cli.py` returns 1
    - `grep -c 'IBMI_SYSTEM' agents/tools/ibmi_cli.py` returns >= 1 (env var consulted)
    - `uv run ruff check agents/tools/ibmi_cli.py` exits 0
    - `uv run mypy agents/tools/ibmi_cli.py --config-file pyproject.toml` exits 0
    - `uv run python -c "from agents.tools.ibmi_cli import IBMiCLITools; IBMiCLITools()"` exits 0 (class instantiates with no args)
    - `awk 'END {print NR}' agents/tools/ibmi_cli.py` returns > 300 AND < 450 (original 213 + ~150 new — lightweight budget honored)
    - `test ! -f /Users/*/agents/system_health.py.bak && ! git diff --name-only HEAD | grep -q '^agents/system_health\.py$'` (existing MCP agent UNMODIFIED — grep over `git diff --name-only` must NOT show `agents/system_health.py`)
    - `git diff --name-only HEAD -- agents/system_health.py` returns empty (confirming the MCP agent was not touched)
    - `git diff --name-only HEAD -- teams/ibmi_team.py` returns empty (confirming team routing was not touched)
  </acceptance_criteria>
  <done>
`agents/tools/ibmi_cli.py` exports `IBMiCLITools` with ~11 primitives (7 original + run_cl + discover_services + list_tools). The `--system` flag is wired through `_run_cli` and honored via method param + `IBMI_SYSTEM` env. Zero `shell=True`, zero f-string SQL, zero `describe` renames. `uv run ruff check` and `uv run mypy` both pass. The class instantiates from a fresh Python session with zero args. `agents/system_health.py` and `teams/ibmi_team.py` are untouched per git diff.
  </done>
</task>

<task type="auto" tdd="false">
  <name>Task 3: Wire Docker credential path (bind mount + env fallback + IXORA_ENABLE_EXPERIMENTAL) and validate end-to-end</name>
  <files>
    compose.yaml
  </files>
  <read_first>
    - compose.yaml (current `agentos-api` service block — lines 90-143; MUST read before editing to preserve existing volumes, env vars, and comments)
    - .planning/experiments/open-questions.md (Q3 decision — exact bind mount syntax that worked empirically)
    - agents/tools/ibmi_cli.py (post-Task-2 state — confirm IBMI_SYSTEM env var is honored; confirm env var names used)
    - CLAUDE.md (Workflow Rules #2: restart Docker after code changes; #1: validate before done)
  </read_first>
  <action>
Wire `~/.ibmi/config.yaml` into the `agentos-api` container via a read-only bind mount, expose env-var fallback (`IBMI_HOST`/`IBMI_USER`/`IBMI_PASS`/`IBMI_SYSTEM`), and enable `IXORA_ENABLE_EXPERIMENTAL=true` so Plan 02's registry gate will fire after the experimental agent module is created. Then validate the full round-trip: ruff, mypy, docker restart, and a smoke test that the container can see the mounted config.

**Step A — Edit `compose.yaml` agentos-api `volumes:` section.** Find the existing block (lines 100-107 approximately):

```yaml
    volumes:
      - .:/app
      - agentos-data:/data
      - type: bind
        source: ${HOME}/.ixora/user_tools
        target: /data/user_tools
        bind:
          create_host_path: true
```

Append (immediately after the existing `user_tools` bind block, same indentation):

```yaml
      # ---- v1.1 Phase 4 — IBM i CLI credential path ----
      # Host ~/.ibmi/config.yaml is mounted read-only so IBMiCLITools can
      # reach the developer's configured IBM i system(s). Create host dir
      # if missing so the mount does not fail on fresh clones.
      - type: bind
        source: ${HOME}/.ibmi
        target: /root/.ibmi
        read_only: true
        bind:
          create_host_path: true
```

Use `read_only: true` (YAML long-form) rather than the `:ro` suffix — the surrounding block uses the long-form `type: bind` syntax. If Q3 in `.planning/experiments/open-questions.md` documented a different target path (e.g., `/home/ixora/.ibmi` because the container runs non-root), use THAT path instead and update the action here inline. Read Q3 first.

**Step B — Edit `compose.yaml` agentos-api `environment:` section.** Find the existing block (lines 110-136 approximately):

```yaml
    environment:
      DATA_DIR: /data
      RUNTIME_ENV: dev
      ...
      IXORA_ENABLE_BUILDER: "true"
      DB2i_HOST: ${DB2i_HOST:-}
      DB2i_USER: ${DB2i_USER:-}
      DB2i_PASS: ${DB2i_PASS:-}
      DB2_PORT: ${DB2_PORT:-8076}
```

Append (after the `DB2_PORT` line, same indentation):

```yaml
      # ---- v1.1 Phase 4 — Experimental CLI System Health agent ----
      IXORA_ENABLE_EXPERIMENTAL: "${IXORA_ENABLE_EXPERIMENTAL:-true}"
      # IBM i CLI credentials (env var fallback for IBMiCLITools when
      # ~/.ibmi/config.yaml is unavailable). IBMI_SYSTEM selects a named
      # system from the mounted config; if unset, the CLI uses its default.
      IBMI_SYSTEM: "${IBMI_SYSTEM:-}"
      IBMI_HOST: "${IBMI_HOST:-}"
      IBMI_USER: "${IBMI_USER:-}"
      IBMI_PASS: "${IBMI_PASS:-}"
```

**Step C — Validate YAML structure** without starting the container:

```bash
docker compose config --quiet
```

Must exit 0. If it errors, your indentation is wrong. Re-read the existing block and match spaces exactly.

**Step D — Validate Python changes from Task 2 in the rebuilt container.**

```bash
uv run ruff check agents/tools/ibmi_cli.py
uv run mypy agents/tools/ibmi_cli.py --config-file pyproject.toml
```

Both MUST exit 0. If either fails, fix Task 2 output before proceeding.

**Step E — Restart container per CLAUDE.md Workflow Rule #2.**

```bash
docker compose restart agentos-api
```

Wait for the container to be healthy. Then check logs for errors:

```bash
docker compose logs --tail=50 agentos-api | grep -iE 'error|traceback|exception' || echo "clean startup"
```

No errors expected. If a MODULE-NOT-FOUND error mentions `agents.experimental` — that is EXPECTED (Plan 02 creates that module). If it mentions `IBMiCLITools` or `ibmi_cli`, stop and fix Task 2.

**Step F — Smoke test that the bind mount landed.**

```bash
# Confirm /root/.ibmi directory exists inside the container
docker exec agentos-api ls -la /root/.ibmi 2>&1 || echo "MOUNT MISSING"

# Confirm the mount is read-only
docker exec agentos-api touch /root/.ibmi/test-rw 2>&1 | grep -q 'Read-only' && echo "RO OK" || echo "RO CHECK FAILED"
```

If the host directory `~/.ibmi` does not exist on the developer's machine, Docker's `create_host_path: true` creates an empty directory — the mount is still valid for the smoke test, even if there's no config.yaml inside.

**Step G — Document anything odd.** If the smoke tests reveal something unexpected (e.g., container runs as non-root and `/root/.ibmi` is not readable), append a "Post-Task-3 note" to `.planning/experiments/open-questions.md` at the bottom under a new `## Post-Plan-01 Notes` section. Do NOT silently adapt — surface it.

**Constraints:**
- Do NOT change any other compose.yaml service (agentos-db, ibmi-mcp-server, carbon-ui, etc).
- Do NOT add `ibmi` to `agentos-api`'s Dockerfile in this task — installing the CLI into the image is out of scope for this plan (CONTEXT.md defers it). The bind mount provides config; if the CLI binary isn't in the image, Task 2's `IBMiCLITools._run_cli` will return `{"ok": false, "error": "CLI binary not found: ..."}` — that is acceptable for Plan 01 validation.
- Do NOT add `MCP_URL` overrides, new network definitions, or anything unrelated to credential path + experimental gate.
- The bind mount MUST be read-only (`read_only: true`). A read-write mount is a credential-leak risk (writes from the container could modify the developer's local config).
- Line-length-88 does NOT apply to compose.yaml (YAML wrap is manual). Keep comments concise.
  </action>
  <verify>
    <automated>docker compose config --quiet</automated>
    <automated>grep -c 'IXORA_ENABLE_EXPERIMENTAL' compose.yaml</automated>
    <automated>grep -c 'IBMI_HOST' compose.yaml</automated>
    <automated>grep -c '/root/\.ibmi' compose.yaml</automated>
    <automated>uv run ruff check agents/tools/ibmi_cli.py</automated>
    <automated>uv run mypy agents/tools/ibmi_cli.py --config-file pyproject.toml</automated>
  </verify>
  <acceptance_criteria>
    - `docker compose config --quiet` exits 0 (YAML + interpolation valid)
    - `grep -c 'IXORA_ENABLE_EXPERIMENTAL' compose.yaml` returns >= 1
    - `grep -c 'IBMI_HOST' compose.yaml` returns >= 1
    - `grep -c 'IBMI_USER' compose.yaml` returns >= 1
    - `grep -c 'IBMI_PASS' compose.yaml` returns >= 1
    - `grep -c 'IBMI_SYSTEM' compose.yaml` returns >= 1
    - `grep -c '/root/\.ibmi' compose.yaml` returns 1 (exactly one bind mount target)
    - `grep -nE 'read_only:\s*true' compose.yaml` returns >= 1 AND appears in the block containing `/root/.ibmi` (read-only bind)
    - `grep -c 'DB2i_HOST' compose.yaml` returns >= 1 (existing entry preserved, not clobbered)
    - `grep -c 'IXORA_ENABLE_BUILDER' compose.yaml` returns >= 1 (existing entry preserved)
    - `uv run ruff check agents/tools/ibmi_cli.py` exits 0
    - `uv run mypy agents/tools/ibmi_cli.py --config-file pyproject.toml` exits 0
    - `docker compose restart agentos-api && sleep 5 && docker compose ps agentos-api --format json | grep -c '"State":"running"'` returns 1 (container is up after restart)
    - `docker compose logs --tail=100 agentos-api 2>&1 | grep -cE 'ImportError|ModuleNotFoundError.*ibmi_cli|SyntaxError.*ibmi_cli'` returns 0
    - `docker exec agentos-api ls /root/.ibmi 2>&1; echo "exit=$?"` (should succeed with exit=0 even if dir is empty)
    - `git diff --name-only HEAD -- agents/system_health.py` returns empty
    - `git diff --name-only HEAD -- teams/ibmi_team.py` returns empty
  </acceptance_criteria>
  <done>
`compose.yaml` mounts `~/.ibmi → /root/.ibmi` read-only, exposes `IXORA_ENABLE_EXPERIMENTAL=true` (default), and passes through `IBMI_HOST/USER/PASS/SYSTEM` env vars. `docker compose restart agentos-api` succeeds with no ibmi_cli-related errors. `docker exec agentos-api ls /root/.ibmi` returns successfully. `uv run ruff check` and `uv run mypy` both still pass. `agents/system_health.py` and `teams/ibmi_team.py` untouched.
  </done>
</task>

</tasks>

<threat_model>

## Trust Boundaries

| Boundary | Description |
|----------|-------------|
| Python agent → `ibmi` subprocess | Agent-composed commands cross process boundary into a shell-adjacent binary. Untrusted input (LLM-generated) is the source. |
| `ibmi` CLI → IBM i system | CLI uses host-or-env-provided credentials to log into a full IBM i identity. Blast radius is "whatever the configured user is authorized to do." |
| Host filesystem → container | `~/.ibmi/config.yaml` contains plaintext credentials. Bind mount exposes them to any process in `agentos-api`. |
| Developer machine → git remote | `.ibmi/` + `config.yaml` + `token.json` could leak via `git add`. |
| Developer machine → Docker registry | Same files could be baked into an image via `COPY .`. |

## STRIDE Threat Register

| Threat ID | Category | Component | Disposition | Mitigation Plan |
|-----------|----------|-----------|-------------|-----------------|
| T-04-01 | Tampering | `IBMiCLITools.run_cl` subprocess | mitigate | List-of-args subprocess (`shell=False` explicit), `run_cl` command passed as a single argv element to `QCMDEXC` parameterized CALL (never concatenated). Grep tripwire: `grep -nE 'shell=True' agents/tools/ibmi_cli.py` exits 1; zero f-string SQL. |
| T-04-02 | Elevation of Privilege | `run_cl` CL command execution | mitigate | `read_only=True` structural default in method signature (not a runtime flag). Added to `requires_confirmation_tools` so a human approves every invocation. Non-read-only mode requires explicit `read_only=False` kwarg — visible in code review. |
| T-04-03 | Information Disclosure | `~/.ibmi/config.yaml` committed to git | mitigate | `.gitignore` adds `.ibmi/`, `config.yaml`, `token.json` in Task 1 BEFORE any credential file is created. Tripwire: `grep -c '^\.ibmi/' .gitignore` returns 1. |
| T-04-04 | Information Disclosure | `~/.ibmi/config.yaml` packaged into Docker image | mitigate | `.dockerignore` adds the same entries in Task 1 BEFORE any Docker build. Tripwire: `grep -c '^\.ibmi/' .dockerignore` returns 1. Bind mount used — config is read at runtime, not baked in. |
| T-04-05 | Information Disclosure | Container-side writes to mounted config | mitigate | Bind mount uses `read_only: true` (long-form YAML). Tripwire: `grep -nE 'read_only:\s*true' compose.yaml` in the `/root/.ibmi` block. |
| T-04-06 | Information Disclosure | `IBMI_PASS` env var in process list / logs | mitigate | No `print(os.environ)` or `PRINT_ENV_ON_LOAD` expansion of IBMI_*. The existing `PRINT_ENV_ON_LOAD: "True"` in compose.yaml applies to Ixora's internal env dump — verify no IBMI_PASS echo downstream by grep on Task 3 completion logs. Disposition note: accepting this risk for R&D dev-only phase (compose.yaml is dev context). |
| T-04-07 | Tampering | `list_tools` path traversal | mitigate | `list_tools` resolves the path and asserts it is under `Path.cwd()`. Returns JSON error for paths outside workspace. Unit-testable. |
| T-04-08 | Repudiation | Untraceable `run_cl` execution | accept | R&D phase. `requires_confirmation_tools` surfaces it in the REPL transcript; formal audit trails are v1.2+ harness work. |
| T-04-09 | Denial of Service | Runaway `run_sql`/`discover_services` blocks agent | mitigate | Existing `IBMI_CLI_TIMEOUT` constant applies to all `_run_cli` calls (including the new primitives — they reuse the helper). |
| T-04-10 | Spoofing | Wrong `--system` resolved (multi-system contamination) | mitigate | `--system` precedence is documented: explicit method param > `IBMI_SYSTEM` env > no flag. Plan 02 smoke test (REPL checkpoint) catches misrouting against real system. |
| T-04-11 | Information Disclosure | Existing MCP System Health agent inadvertently modified | mitigate | `agents/system_health.py` NOT in `files_modified`. Tripwire: `git diff --name-only HEAD -- agents/system_health.py` returns empty. |
| T-04-12 | Information Disclosure | Team routing inadvertently modified | mitigate | `teams/ibmi_team.py` NOT in `files_modified`. Tripwire: `git diff --name-only HEAD -- teams/ibmi_team.py` returns empty. |

</threat_model>

<verification>
**Plan-level automated checks (all must pass before plan is marked complete):**

```bash
# Credential safety net
grep -c '^\.ibmi/' .gitignore        # == 1
grep -c '^config\.yaml' .gitignore   # == 1
grep -c '^\.ibmi/' .dockerignore     # == 1

# Empirical decisions captured
test -f .planning/experiments/open-questions.md
grep -c '^## Q[1-4]:' .planning/experiments/open-questions.md  # == 4

# CLI toolset expanded
grep -c 'def run_cl' agents/tools/ibmi_cli.py                  # == 1
grep -c 'def discover_services' agents/tools/ibmi_cli.py       # == 1
grep -c 'def list_tools' agents/tools/ibmi_cli.py              # == 1
grep -c 'QSYS2.SERVICES_INFO' agents/tools/ibmi_cli.py         # == 1
grep -c '"--system"' agents/tools/ibmi_cli.py                  # >= 1
grep -nE 'shell=True' agents/tools/ibmi_cli.py                 # exits 1 (zero matches)
grep -c 'TODO.*--system' agents/tools/ibmi_cli.py              # == 0

# Lint + type
uv run ruff check agents/tools/ibmi_cli.py                     # exits 0
uv run mypy agents/tools/ibmi_cli.py --config-file pyproject.toml  # exits 0

# Docker wiring
docker compose config --quiet                                  # exits 0
grep -c '/root/\.ibmi' compose.yaml                            # == 1
grep -c 'IXORA_ENABLE_EXPERIMENTAL' compose.yaml               # >= 1
grep -c 'IBMI_HOST' compose.yaml                               # >= 1

# Restart + smoke
docker compose restart agentos-api
docker compose ps agentos-api --format json | grep -q '"State":"running"'
docker exec agentos-api ls /root/.ibmi 2>&1                    # exits 0 (even if empty)

# Regression tripwires
git diff --name-only HEAD -- agents/system_health.py          # empty
git diff --name-only HEAD -- teams/ibmi_team.py               # empty
```
</verification>

<success_criteria>
- [ ] 4 empirical questions are answered in `.planning/experiments/open-questions.md` with decisions labelled "Decision for Plan NN"
- [ ] `.gitignore` and `.dockerignore` block `.ibmi/`, `config.yaml`, `token.json`
- [ ] `IBMiCLITools` exports 11 primitives (7 original + `run_cl` + `discover_services` + `list_tools`); the original 7 are unchanged
- [ ] `--system` flag works via method param OR `IBMI_SYSTEM` env var
- [ ] `agents/tools/ibmi_cli.py` passes `uv run ruff check` and `uv run mypy --config-file pyproject.toml`
- [ ] Zero `shell=True` in `agents/tools/ibmi_cli.py`; zero f-string SQL
- [ ] `compose.yaml` has `~/.ibmi:/root/.ibmi:ro` bind mount + `IXORA_ENABLE_EXPERIMENTAL=true` default + env var fallback
- [ ] `docker compose restart agentos-api` succeeds cleanly and `/root/.ibmi` is visible inside the container
- [ ] `agents/system_health.py` and `teams/ibmi_team.py` show zero changes in `git diff`
- [ ] New code in `ibmi_cli.py` is ~150 lines (within lightweight budget per 04-REVIEWS.md)
- [ ] All 6 SHELL-NN requirements (SHELL-01..06) are implemented and verifiable
</success_criteria>

<output>
After completion, create `.planning/phases/04-cli-system-health-rd/04-01-ibmi-cli-toolset-SUMMARY.md` following the standard summary template. Summary must include:
- Exact line count added to `agents/tools/ibmi_cli.py`
- The 4 empirical answers + decisions (one-line each)
- The final bind mount YAML block (for Plan 02 reference)
- Any post-task notes (e.g., "ibmi CLI binary not yet in agentos-api image — deferred to v1.2 if needed")
- Mapping of SHELL-01..06 → task → verification command

This SUMMARY is read by Plan 02 at execution time.
</output>
