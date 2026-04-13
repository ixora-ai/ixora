---
phase: 04-cli-system-health-rd
plan: 05
type: execute
wave: 3
depends_on: [02, 03, 04]
files_modified:
  - agents/experimental/__init__.py
  - agents/experimental/system_health_cli.py
  - agents/instructions/ibmi-system-health-cli.md
  - app/registry.py
  - cli.py
autonomous: true
requirements: [AGT-01, AGT-02, AGT-03, AGT-04]
tags: [r-and-d, ibmi, agent, registry]
must_haves:
  truths:
    - "A new Python module `agents/experimental/system_health_cli.py` exists with `AGENT_ID = \"ibmi-system-health-cli\"` declared as a module-level string literal"
    - "The experimental agent is a FRESH `Agent(...)` instance — NOT `system_health_agent.deep_copy(...)`"
    - "The experimental agent uses `IBMiCLITools()` + `Skills([LocalSkills('.agents/skills/health-check-sql')])`, NOT MCP tools"
    - "The experimental agent loads only when `IXORA_ENABLE_EXPERIMENTAL=true` (mirrors `IXORA_ENABLE_BUILDER` gate at `app/registry.py:130-133`)"
    - "The experimental agent is NOT in `teams/ibmi_team.py` dependency list (AGT-04 — team routing untouched)"
    - "Developer can run `uv run python cli.py --agent system-health-cli` and get an interactive REPL (AGT-02)"
    - "Existing `agents/system_health.py` (MCP-based) is UNCHANGED and still loads"
  artifacts:
    - path: "agents/experimental/__init__.py"
      provides: "Package marker for experimental agents"
      contains: ""
    - path: "agents/experimental/system_health_cli.py"
      provides: "Fresh Agent instance with IBMiCLITools + health-check-sql skill"
      exports: ["system_health_cli_agent", "AGENT_ID"]
      contains: "AGENT_ID = \"ibmi-system-health-cli\""
      min_lines: 60
    - path: "agents/instructions/ibmi-system-health-cli.md"
      provides: "Mission file (30-60 lines — WHO/WHAT/WHEN per docs/agents.md)"
      contains: "System Health"
    - path: "app/registry.py"
      provides: "Conditional registry insertion gated by IXORA_ENABLE_EXPERIMENTAL"
      contains: "IXORA_ENABLE_EXPERIMENTAL"
    - path: "cli.py"
      provides: "REPL entry — adds `system-health-cli` to the AGENTS dict"
      contains: "system-health-cli"
  key_links:
    - from: "agents/experimental/system_health_cli.py"
      to: ".agents/skills/health-check-sql/SKILL.md (Plan 04)"
      via: "LocalSkills(str(SKILLS_DIR / 'health-check-sql'))"
      pattern: "health-check-sql"
    - from: "agents/experimental/system_health_cli.py"
      to: "agents/tools/ibmi_cli.py::IBMiCLITools (Plan 02)"
      via: "import IBMiCLITools + instantiate in `tools = [...]`"
      pattern: "IBMiCLITools"
    - from: "app/registry.py"
      to: "agents/experimental/system_health_cli.py"
      via: "`if _getenv('IXORA_ENABLE_EXPERIMENTAL')` gate appending to `_STANDALONE_AGENT_MODULES`"
      pattern: "IXORA_ENABLE_EXPERIMENTAL"
    - from: "cli.py"
      to: "agents.experimental.system_health_cli"
      via: "AGENTS dict entry"
      pattern: "system-health-cli"
---

<objective>
Create the experimental CLI-based System Health agent that composes the IBMiShell primitives (from Plan 02) + the `health-check-sql` skill (from Plan 04) into a fresh `Agent(...)` instance — running side-by-side with the existing MCP-based `system_health_agent` but deliberately NOT in team routing. Gate registry insertion on `IXORA_ENABLE_EXPERIMENTAL=true` (from Plan 03), mirroring the existing `IXORA_ENABLE_BUILDER` pattern at `app/registry.py:130-133`. Wire `cli.py` so `uv run python cli.py --agent system-health-cli` launches an interactive REPL. Do NOT use `Agent.deep_copy()` — per CONTEXT.md the research verified `deep_copy` shares MCP tools by reference and is designed for per-request model swaps, not architecture variants.

Purpose: Assembly — compose all the Phase 4 infrastructure (shell, skill, docker config) into a working agent.
Output: New experimental package + mission file + registry gate + CLI entry.

Requirements:
- **AGT-01**: New module with `AGENT_ID = "ibmi-system-health-cli"`, fresh `Agent(...)`, IBMiCLITools + skill (NOT deep_copy)
- **AGT-02**: `cli.py` launches the REPL via `--agent system-health-cli`
- **AGT-03**: `IXORA_ENABLE_EXPERIMENTAL` gate in `app/registry.py` mirrors `IXORA_ENABLE_BUILDER`
- **AGT-04**: NOT added to `teams/ibmi_team.py` — does not appear in team routing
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
@.planning/phases/04-cli-system-health-rd/04-02-ibmishell-expansion-SUMMARY.md
@.planning/phases/04-cli-system-health-rd/04-03-docker-config-integration-SUMMARY.md
@.planning/phases/04-cli-system-health-rd/04-04-health-check-sql-skill-SUMMARY.md
@.planning/research/ARCHITECTURE.md
@./CLAUDE.md
@agents/system_health.py
@agents/agent_builder.py
@agents/tools/ibmi_cli.py
@agents/instructions/ibmi-system-health.md
@app/registry.py
@cli.py
@teams/ibmi_team.py

<interfaces>
<!-- The structural reference: agents/system_health.py (existing, DO NOT MODIFY) -->
<!-- Copy the SHAPE, but swap MCP tools for IBMiCLITools + swap skill dir -->

```python
# agents/system_health.py (current, for reference)
from agno.agent import Agent
from agno.db.postgres import PostgresDb
from agno.skills import LocalSkills, Skills

from agents.base import _AGENT_DEFAULTS, get_model
from agents.config import (
    CORE_SQL_TOOLS,
    DEFAULT_MODEL_ID,
    DEFAULT_TEAM_MODEL_ID,
    SKILLS_DIR,
    SQL_CONFIRMATION_TOOLS,
)
from learnings import Namespace, get_agent_learning
from agents.utils.common import (
    DOMAIN_RULES,
    FORMATTING,
    GUARDRAILS,
    LEARNING,
    SQL_POLICY,
    build_instructions,
)
from agents.utils.toolsets import collect_tools, exa_tools, mcp_tools
from db.session import db_url

from agents.config import system_agent_id, system_agent_name

AGENT_ID = "ibmi-system-health"
NAME = system_agent_name("IBM i System Health Agent")
DESCRIPTION = """..."""

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    DOMAIN_RULES,
    SQL_POLICY,
    LEARNING,
    FORMATTING,
    agent_id=AGENT_ID,
)

tools = collect_tools(
    mcp_tools([...]),
    exa_tools(),
)

HEALTH_SKILLS = ["health-check"]
skills = Skills(
    loaders=[LocalSkills(str(SKILLS_DIR / s)) for s in HEALTH_SKILLS]
)

system_health_agent = Agent(
    id=system_agent_id(AGENT_ID),
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    skills=skills,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.HEALTH),
    **_AGENT_DEFAULTS,
)
```

<!-- The registry gate precedent to mirror: app/registry.py lines 127-133 -->
```python
# Conditionally add the agent builder (local Docker only).
from os import getenv as _getenv

if _getenv("IXORA_ENABLE_BUILDER"):
    _STANDALONE_AGENT_MODULES += (
        ("agents.agent_builder", "agent_builder_agent"),
    )
```

<!-- Also extend _DEFAULT_AGENT_MODULE_ORDER if the agent should appear in default selection order -->
```python
# app/registry.py lines 293-294
if _getenv("IXORA_ENABLE_BUILDER"):
    _DEFAULT_AGENT_MODULE_ORDER += ("agents.agent_builder",)
```

<!-- cli.py AGENTS dict shape (line 26-53) -->
```python
@dataclass(frozen=True)
class AgentSpec:
    module: str
    attr: str
    label: str

AGENTS: dict[str, AgentSpec] = {
    "system-health": AgentSpec(
        "agents.system_health", "system_health_agent", "IBM i System Health Agent"
    ),
    # ... 8 others ...
}
```

<!-- teams/ibmi_team.py dependencies — DO NOT add experimental agent here -->
<!-- Already at app/registry.py lines 228-246, coordinator deps list. -->
```
</interfaces>
</context>

<tasks>

<task type="auto" tdd="false">
  <name>Task 1: Create experimental package + fresh Agent module + mission file</name>
  <files>agents/experimental/__init__.py, agents/experimental/system_health_cli.py, agents/instructions/ibmi-system-health-cli.md</files>
  <read_first>
    - agents/system_health.py (full file — this is the structural reference; copy the shape, swap tools + skill)
    - agents/agent_builder.py (for the minimal-agent pattern using IBMiCLITools — lines 1-70)
    - agents/instructions/ibmi-system-health.md (existing mission file — 45 lines; use as length/tone reference for the new file)
    - .planning/phases/04-cli-system-health-rd/04-CONTEXT.md (lines 29-49 — architecture approach, why no deep_copy)
    - .planning/research/ARCHITECTURE.md (lines 100-130 — the distinct-module pattern)
    - agents/tools/ibmi_cli.py (AFTER Plan 02 — the expanded 11-method IBMiCLITools)
  </read_first>
  <action>
    Create three new files.

    **File 1: `agents/experimental/__init__.py`** — empty package marker:

    ```python
    """Experimental Ixora agents — gated by IXORA_ENABLE_EXPERIMENTAL env var.

    Phase 4 R&D (v1.1 milestone). Contains variant agents under active
    experimentation; not wired into team routing and not included in
    default deployments. See `.planning/phases/04-cli-system-health-rd/`.
    """
    ```

    **File 2: `agents/experimental/system_health_cli.py`** — the fresh Agent instance. Target 70-100 lines. Structure:

    ```python
    """
    IBM i System Health Agent — CLI variant (Phase 4 R&D).

    Experimental variant that uses IBMiCLITools primitives + the
    `health-check-sql` skill instead of the 13 curated MCP tools used by
    `agents/system_health.py`. Runs side-by-side; gated by
    IXORA_ENABLE_EXPERIMENTAL=true. NOT in team routing.

    This is a fresh Agent(...) instance — NOT Agent.deep_copy() — because
    deep_copy shares tools by reference (see
    .planning/research/ARCHITECTURE.md for the verification).

    Test: uv run python -m agents.experimental.system_health_cli
    REPL: uv run python cli.py --agent system-health-cli
    """

    from agno.agent import Agent
    from agno.db.postgres import PostgresDb
    from agno.skills import LocalSkills, Skills

    from agents.base import _AGENT_DEFAULTS, get_model
    from agents.config import (
        DEFAULT_MODEL_ID,
        SKILLS_DIR,
        system_agent_id,
        system_agent_name,
    )
    from agents.tools.ibmi_cli import IBMiCLITools
    from agents.utils.common import (
        FORMATTING,
        GUARDRAILS,
        LEARNING,
        SQL_POLICY,
        build_instructions,
    )
    from agents.utils.toolsets import collect_tools
    from db.session import db_url
    from learnings import Namespace, get_agent_learning

    # =============================================================================
    # Agent Configuration
    # =============================================================================

    AGENT_ID = "ibmi-system-health-cli"
    NAME = system_agent_name("IBM i System Health Agent (CLI)")

    DESCRIPTION = """\
    EXPERIMENTAL (Phase 4 R&D). CLI-based System Health agent variant that \
    uses IBMiShell primitives + inline SQL patterns from the health-check-sql \
    skill instead of curated MCP tools. Runs side-by-side with the MCP-based \
    agent; not in team routing.\
    """

    # =============================================================================
    # Instructions
    # =============================================================================

    INSTRUCTIONS = build_instructions(
        GUARDRAILS,
        SQL_POLICY,
        LEARNING,
        FORMATTING,
        agent_id=AGENT_ID,
    )

    # =============================================================================
    # Tools — IBMiShell primitives (no MCP, no Exa)
    # =============================================================================

    tools = collect_tools(
        IBMiCLITools(),
    )

    # =============================================================================
    # Skills — health-check-sql (SQL patterns, not tool dispatch)
    # =============================================================================

    HEALTH_CLI_SKILLS = ["health-check-sql"]

    skills = Skills(
        loaders=[
            LocalSkills(str(SKILLS_DIR / skill_name))
            for skill_name in HEALTH_CLI_SKILLS
        ]
    )

    # =============================================================================
    # Agent Instance — fresh Agent(...), NOT deep_copy (see module docstring)
    # =============================================================================

    system_health_cli_agent = Agent(
        id=system_agent_id(AGENT_ID),
        name=NAME,
        model=get_model(model_id=DEFAULT_MODEL_ID),
        description=DESCRIPTION,
        instructions=INSTRUCTIONS,
        tools=tools,
        skills=skills,
        db=PostgresDb(id="agno-storage", db_url=db_url),
        learning=get_agent_learning(Namespace.HEALTH),
        **_AGENT_DEFAULTS,
    )

    if __name__ == "__main__":
        system_health_cli_agent.print_response(
            "What's the current CPU load on the system?",
            stream=True,
        )
    ```

    **Key shape decisions:**
    - `AGENT_ID` is a bare module-level string literal — MUST be parseable by `app/registry.py::_extract_string_constant` (AST walker at lines 50-75). Do NOT put it inside a function or class.
    - `tools = collect_tools(IBMiCLITools())` — one argument. No `mcp_tools([...])`, no `exa_tools()`. Deliberate — this is the experiment.
    - `HEALTH_CLI_SKILLS = ["health-check-sql"]` — points at the Plan 04 skill dir.
    - `Namespace.HEALTH` is shared with the MCP variant. Per CONTEXT.md the default is shared; we split only if measured contamination — this phase doesn't split.
    - Instructions: omit `DOMAIN_RULES` — that block contains curated tool guidance that doesn't apply here. Keep GUARDRAILS + SQL_POLICY + LEARNING + FORMATTING.
    - No `system_health_cli_team_member` deep_copy variant. The agent is NOT in team routing per AGT-04.

    **File 3: `agents/instructions/ibmi-system-health-cli.md`** — mission file. Target 30-60 lines. Follow the pattern at `agents/instructions/ibmi-system-health.md` but adapt for the CLI variant:

    ```markdown
    ## Mission

    You are the **IBM i System Health Agent (CLI variant)** — the Phase 4 R&D
    experimental variant. You monitor IBM i system performance and diagnose
    resource issues using raw SQL against QSYS2 performance services, via the
    `ibmi` CLI primitives. You translate questions like "how is the system
    doing?" into the right QSYS2 SQL patterns using the `health-check-sql`
    skill.

    Your users are IBM i administrators running experiments to validate
    whether a skill-plus-primitives architecture can match or exceed the
    curated-MCP-tool architecture for System Health questions.

    ## Scope

    **In scope:**
    - Overall system health via `QSYS2.SYSTEM_STATUS`
    - Top CPU-consuming jobs via `QSYS2.ACTIVE_JOB_INFO`
    - Storage / ASP usage via `QSYS2.ASP_INFO` / `QSYS2.USER_STORAGE`
    - Memory pool pressure via `QSYS2.MEMORY_POOL_INFO`
    - System value lookup via `QSYS2.SYSTEM_VALUE_INFO`

    **Out of scope — DO NOT redirect to other agents, just decline:**
    - Security assessments or compliance
    - Database schema exploration
    - Query performance / index strategy
    - PTF management, system configuration, licensing
    - Job management, locks, spool files, CL commands unless they map to
      the System Health patterns above

    **Important: you are NOT in team routing.** Users reach you explicitly
    via `cli.py --agent system-health-cli`. Do not attempt to delegate.

    ## Core Behaviors

    - **Skills-first** — Load the `health-check-sql` skill BEFORE writing any
      SQL. It contains the canonical patterns with TR annotations and
      recovery clauses. Do not invent SQL from training data when the skill
      already has a pattern.
    - **Describe before query** — For any QSYS2 view you're uncertain about,
      call `describe` first to confirm column availability. TR-level
      mismatches silently return NULL rather than erroring.
    - **NULL means "unknown", not "zero"** — If a metric column returns NULL,
      flag it as "TR mismatch suspected" rather than reporting 0.
    - **Severity-rated** — Use the thresholds from the skill (Pattern 1) to
      classify findings as Normal / Warning / Critical.
    - **Keep the experiment clean** — Do NOT call any MCP tools. Your tool
      surface is `IBMiCLITools` only: `run_sql`, `run_cl`, `run_tool`,
      `list_schemas`, `list_tables`, `list_columns`, `describe`,
      `validate_sql`, `discover_services`, `list_tools`.
    ```

    **After creating all 3 files:**
    ```bash
    uv run ruff check agents/experimental/ agents/experimental/system_health_cli.py
    uv run mypy agents/experimental/system_health_cli.py --config-file pyproject.toml
    ```

    Fix any issues before moving on.

    **Smoke test (no container restart yet — Task 2 handles registry):**
    ```bash
    uv run python -c "
    from agents.experimental.system_health_cli import AGENT_ID, system_health_cli_agent
    assert AGENT_ID == 'ibmi-system-health-cli'
    assert system_health_cli_agent.id == 'ibmi-system-health-cli'
    print('OK')
    "
    ```
  </action>
  <verify>
    <automated>test -f agents/experimental/__init__.py && test -f agents/experimental/system_health_cli.py && test -f agents/instructions/ibmi-system-health-cli.md && grep -q 'AGENT_ID = "ibmi-system-health-cli"' agents/experimental/system_health_cli.py && ! grep -q 'deep_copy' agents/experimental/system_health_cli.py && ! grep -q 'mcp_tools' agents/experimental/system_health_cli.py && uv run ruff check agents/experimental/ && uv run mypy agents/experimental/system_health_cli.py --config-file pyproject.toml</automated>
  </verify>
  <acceptance_criteria>
    - `test -f agents/experimental/__init__.py` exits 0
    - `test -f agents/experimental/system_health_cli.py` exits 0
    - `test -f agents/instructions/ibmi-system-health-cli.md` exits 0
    - `grep -q '^AGENT_ID = "ibmi-system-health-cli"$' agents/experimental/system_health_cli.py` exits 0 (module-level string literal — MUST parse via AST extractor)
    - `grep -q 'system_health_cli_agent = Agent(' agents/experimental/system_health_cli.py` exits 0 (fresh Agent instance, not deep_copy)
    - `grep -q 'deep_copy' agents/experimental/system_health_cli.py` exits 1 (MUST NOT use deep_copy)
    - `grep -q 'mcp_tools' agents/experimental/system_health_cli.py` exits 1 (MUST NOT import MCP tools)
    - `grep -q 'IBMiCLITools' agents/experimental/system_health_cli.py` exits 0 (uses the shell toolkit)
    - `grep -q 'health-check-sql' agents/experimental/system_health_cli.py` exits 0 (loads the Plan 04 skill)
    - `grep -q 'HEALTH_CLI_SKILLS' agents/experimental/system_health_cli.py` exits 0 (skills list declared)
    - Mission file length: `[ $(wc -l < agents/instructions/ibmi-system-health-cli.md) -ge 20 ] && [ $(wc -l < agents/instructions/ibmi-system-health-cli.md) -le 80 ]` (30-60 target with headroom)
    - `grep -q 'health-check-sql' agents/instructions/ibmi-system-health-cli.md` exits 0 (mission file mentions the skill)
    - `grep -q 'Phase 4' agents/instructions/ibmi-system-health-cli.md` exits 0 (R&D context explicit)
    - `uv run ruff check agents/experimental/` exits 0
    - `uv run mypy agents/experimental/system_health_cli.py --config-file pyproject.toml` exits 0
    - `uv run python -c "from agents.experimental.system_health_cli import AGENT_ID; assert AGENT_ID == 'ibmi-system-health-cli'"` exits 0
    - `uv run python -c "from agents.experimental.system_health_cli import system_health_cli_agent; assert system_health_cli_agent.id == 'ibmi-system-health-cli'"` exits 0 (Agent constructed with the right id — confirms imports + config resolve)
  </acceptance_criteria>
  <done>
    Three new files exist; AGENT_ID is a module-level string literal; no deep_copy; no mcp_tools; ruff/mypy clean; Python can import the module and access the configured agent instance.
  </done>
</task>

<task type="auto" tdd="false">
  <name>Task 2: Add IXORA_ENABLE_EXPERIMENTAL gate to app/registry.py</name>
  <files>app/registry.py</files>
  <read_first>
    - app/registry.py (lines 105-135 — the existing gate precedent for `agents.agent_builder`)
    - app/registry.py (lines 275-295 — the `_DEFAULT_AGENT_MODULE_ORDER` tuple that also needs updating)
    - teams/ibmi_team.py (verify the experimental agent is NOT listed — if it IS, this plan has a conflict)
  </read_first>
  <action>
    Modify `app/registry.py` to conditionally register the experimental agent. Mirror the existing `IXORA_ENABLE_BUILDER` pattern EXACTLY — two edits needed.

    **Edit 1: Append to `_STANDALONE_AGENT_MODULES` under the experimental gate.**

    After the existing block at lines 127-133 (the `IXORA_ENABLE_BUILDER` gate), add a new gate block for experimental:

    ```python
    # Conditionally add the agent builder (local Docker only).
    from os import getenv as _getenv  # noqa: E402

    if _getenv("IXORA_ENABLE_BUILDER"):
        _STANDALONE_AGENT_MODULES += (  # type: ignore[assignment]
            ("agents.agent_builder", "agent_builder_agent"),
        )

    # Phase 4 (v1.1 R&D): conditionally add the experimental CLI-based System Health agent.
    # Mirrors the IXORA_ENABLE_BUILDER pattern. NOT added to teams — standalone REPL only.
    if _getenv("IXORA_ENABLE_EXPERIMENTAL"):
        _STANDALONE_AGENT_MODULES += (  # type: ignore[assignment]
            ("agents.experimental.system_health_cli", "system_health_cli_agent"),
        )
    ```

    **IMPORTANT:** Re-use the existing `_getenv` import — do NOT re-import it. The existing line `from os import getenv as _getenv  # noqa: E402` is imported once and used twice.

    **Edit 2: Append to `_DEFAULT_AGENT_MODULE_ORDER` under the same gate.**

    At lines 293-294, extend the existing pattern:

    ```python
    if _getenv("IXORA_ENABLE_BUILDER"):
        _DEFAULT_AGENT_MODULE_ORDER += ("agents.agent_builder",)  # type: ignore[assignment]

    if _getenv("IXORA_ENABLE_EXPERIMENTAL"):
        _DEFAULT_AGENT_MODULE_ORDER += ("agents.experimental.system_health_cli",)  # type: ignore[assignment]
    ```

    **Do NOT:**
    - Add the experimental agent to `_IBMI_AGENT_MODULES` (that injects knowledge deps; the CLI agent doesn't need them)
    - Add to `_RAG_AGENT_MODULES` (no RAG deps)
    - Modify the `TEAMS` dict (lines 228-256) — the `ibmi-team` coordinator MUST NOT depend on the experimental agent (AGT-04)
    - Remove the existing `IXORA_ENABLE_BUILDER` block

    **AGT-04 verification: before committing, confirm teams/ibmi_team.py does NOT reference the experimental agent.**

    ```bash
    grep -n 'system_health_cli\|ibmi-system-health-cli\|agents\.experimental' teams/ibmi_team.py
    # expected: exit 1 (no matches)
    ```

    If a match appears, that means someone already added the experimental agent to team routing. STOP and investigate; the phase's AGT-04 constraint has been violated.

    **After edits:**
    ```bash
    uv run ruff check app/registry.py
    uv run mypy app/registry.py --config-file pyproject.toml
    ```

    **Smoke test WITHOUT the env var (default — should NOT load the experimental agent):**
    ```bash
    uv run python -c "
    import os
    os.environ.pop('IXORA_ENABLE_EXPERIMENTAL', None)
    from importlib import reload
    import app.registry as r
    reload(r)
    assert 'ibmi-system-health-cli' not in r.AGENTS, 'Experimental agent should NOT load without the env var'
    print('GATE OFF: OK')
    "
    ```

    **Smoke test WITH the env var (should load the experimental agent):**
    ```bash
    uv run python -c "
    import os
    os.environ['IXORA_ENABLE_EXPERIMENTAL'] = 'true'
    from importlib import reload
    import app.registry as r
    reload(r)
    assert 'ibmi-system-health-cli' in r.AGENTS, f'Experimental agent should load with the env var; got keys: {list(r.AGENTS.keys())}'
    print('GATE ON: OK')
    "
    ```

    **Docker restart per CLAUDE.md rule #2:**
    ```bash
    docker compose restart agentos-api
    sleep 3
    docker compose logs --tail 50 agentos-api | grep -i 'ibmi-system-health'
    ```

    Expected: both `ibmi-system-health` (MCP) and `ibmi-system-health-cli` (CLI) appear in the agent loader logs, confirming dual-agent coexistence.
  </action>
  <verify>
    <automated>grep -q 'IXORA_ENABLE_EXPERIMENTAL' app/registry.py && grep -q 'agents\.experimental\.system_health_cli' app/registry.py && ! grep -q 'system_health_cli\|ibmi-system-health-cli\|agents\.experimental' teams/ibmi_team.py && uv run ruff check app/registry.py && uv run mypy app/registry.py --config-file pyproject.toml</automated>
  </verify>
  <acceptance_criteria>
    - `grep -c 'IXORA_ENABLE_EXPERIMENTAL' app/registry.py` returns 2 (one in `_STANDALONE_AGENT_MODULES` gate, one in `_DEFAULT_AGENT_MODULE_ORDER` gate)
    - `grep -q 'agents\.experimental\.system_health_cli' app/registry.py` exits 0
    - `grep -q 'system_health_cli_agent' app/registry.py` exits 0 (attr name passed correctly)
    - `grep -cE 'IXORA_ENABLE_BUILDER' app/registry.py` returns 2 (existing pattern untouched — 2 occurrences, one per gate)
    - AGT-04 check: `grep -nE 'system_health_cli|ibmi-system-health-cli|agents\.experimental' teams/ibmi_team.py` exits 1 (no matches — team routing untouched)
    - `uv run ruff check app/registry.py` exits 0
    - `uv run mypy app/registry.py --config-file pyproject.toml` exits 0
    - Gate-off smoke test: `uv run python -c "import os; os.environ.pop('IXORA_ENABLE_EXPERIMENTAL', None); import importlib, app.registry; importlib.reload(app.registry); assert 'ibmi-system-health-cli' not in app.registry.AGENTS"` exits 0
    - Gate-on smoke test: `uv run python -c "import os; os.environ['IXORA_ENABLE_EXPERIMENTAL']='true'; import importlib, app.registry; importlib.reload(app.registry); assert 'ibmi-system-health-cli' in app.registry.AGENTS"` exits 0
    - `docker compose restart agentos-api` returns exit 0 (CLAUDE.md rule compliance)
    - `docker compose logs --tail 100 agentos-api | grep -q 'ibmi-system-health-cli'` exits 0 (agent registered at startup — the registry accepted it and factory loaded it)
  </acceptance_criteria>
  <done>
    Registry gate mirrors `IXORA_ENABLE_BUILDER` exactly. Both `_STANDALONE_AGENT_MODULES` and `_DEFAULT_AGENT_MODULE_ORDER` updated. Team routing NOT touched (AGT-04 verified). Gate-off and gate-on smoke tests pass. Docker restarted and logs show the experimental agent loaded.
  </done>
</task>

<task type="auto" tdd="false">
  <name>Task 3: Add system-health-cli entry to cli.py AGENTS dict</name>
  <files>cli.py</files>
  <read_first>
    - cli.py (lines 19-53 — AgentSpec dataclass + AGENTS dict shape)
    - agents/experimental/system_health_cli.py (confirm attr name is `system_health_cli_agent`)
  </read_first>
  <action>
    Modify `cli.py` to add a new entry to the `AGENTS` dict so users can run `uv run python cli.py --agent system-health-cli` (AGT-02).

    Insert a new entry in the `AGENTS` dict immediately AFTER the existing `"system-health"` entry (current lines 30-32):

    ```python
    AGENTS: dict[str, AgentSpec] = {
        "security": AgentSpec(
            "agents.security_assistant", "security_assistant", "IBM i Security Agent"
        ),
        "system-health": AgentSpec(
            "agents.system_health", "system_health_agent", "IBM i System Health Agent"
        ),
        "system-health-cli": AgentSpec(
            "agents.experimental.system_health_cli",
            "system_health_cli_agent",
            "IBM i System Health Agent (CLI variant — Phase 4 R&D)",
        ),
        "db-explorer": AgentSpec(
            # ... rest unchanged
    ```

    **Keep alphabetical-ish grouping** — `system-health-cli` next to `system-health` makes sense. Do NOT sort the whole dict; the existing order (which `parse_args` sorts lexicographically via `choices=sorted(AGENTS.keys())`) is fine.

    **Nothing else in `cli.py` needs to change.** `load_agent`, `run_repl`, `run_once`, `parse_args`, `list_agents` all work via the dict and don't need modification.

    **After the edit:**
    ```bash
    uv run ruff check cli.py
    uv run mypy cli.py --config-file pyproject.toml
    ```

    **Smoke test — prove `--list` surfaces the new agent:**
    ```bash
    uv run python cli.py --list 2>&1 | grep 'system-health-cli'
    ```

    Expected: one line matching, showing `system-health-cli    IBM i System Health Agent (CLI variant — Phase 4 R&D)`.

    **Smoke test — prove `load_agent` resolves the new module:**
    ```bash
    IXORA_ENABLE_EXPERIMENTAL=true uv run python -c "
    from cli import load_agent
    agent = load_agent('system-health-cli')
    print(f'Loaded: {agent.id}')
    assert agent.id == 'ibmi-system-health-cli'
    "
    ```

    Note: `cli.py` imports the module directly via `importlib.import_module` — it does NOT go through `app/registry.py`. That means the env var gate from Task 2 is NOT enforced by the REPL. That's intentional: the REPL is a dev tool that can always reach the experimental agent. Only the AgentOS / factory / team-coordinator paths are gated.

    **Final integration smoke test:**
    ```bash
    # Confirm the REPL launches without immediately crashing
    echo "/quit" | IXORA_ENABLE_EXPERIMENTAL=true uv run python cli.py --agent system-health-cli 2>&1 | head -10
    ```

    Expected output should include something like `Interactive Agent CLI (active: system-health-cli)` and then `Exiting.` after the `/quit` command. If the REPL crashes on startup (e.g. import error, skill loader error, IBMiCLITools init error), this smoke test fails and the task is not done.
  </action>
  <verify>
    <automated>grep -q '"system-health-cli"' cli.py && grep -q 'system_health_cli_agent' cli.py && uv run ruff check cli.py && uv run mypy cli.py --config-file pyproject.toml && uv run python cli.py --list 2>&1 | grep -q 'system-health-cli'</automated>
  </verify>
  <acceptance_criteria>
    - `grep -q '"system-health-cli"' cli.py` exits 0
    - `grep -q 'agents\.experimental\.system_health_cli' cli.py` exits 0
    - `grep -q 'system_health_cli_agent' cli.py` exits 0
    - `uv run ruff check cli.py` exits 0
    - `uv run mypy cli.py --config-file pyproject.toml` exits 0
    - `uv run python cli.py --list 2>&1 | grep -q 'system-health-cli'` exits 0 (new agent appears in `--list`)
    - `uv run python cli.py --list 2>&1 | grep -q 'Phase 4 R&D'` exits 0 (label is informative)
    - Smoke test — load_agent resolves: `uv run python -c "from cli import load_agent; a = load_agent('system-health-cli'); assert a.id == 'ibmi-system-health-cli'"` exits 0
    - REPL startup smoke: `echo "/quit" | uv run python cli.py --agent system-health-cli 2>&1 | grep -q 'Interactive Agent CLI (active: system-health-cli)'` exits 0 (REPL launches cleanly and responds to /quit)
    - `grep -nE 'system_health_cli|ibmi-system-health-cli|agents\.experimental' teams/ibmi_team.py` exits 1 (AGT-04 re-verified — still not in team routing)
  </acceptance_criteria>
  <done>
    `cli.py` has a `system-health-cli` entry; `uv run python cli.py --list` shows it; `uv run python cli.py --agent system-health-cli` launches the REPL cleanly; ruff/mypy clean; team routing still untouched.
  </done>
</task>

</tasks>

<threat_model>
## Trust Boundaries

| Boundary | Description |
|----------|-------------|
| Experimental agent module <-> existing MCP agent | Fresh Agent instance must NOT share tools, db, or state references with `system_health_agent` |
| Registry gate <-> factory loader | Gate must be enforced by the factory path, but the REPL path (cli.py) can bypass it (intentional — dev tool) |
| Team routing <-> experimental agent | Experimental agent must NOT appear in `teams/ibmi_team.py` dependency list (AGT-04) |

## STRIDE Threat Register

| Threat ID | Category | Component | Disposition | Mitigation Plan |
|-----------|----------|-----------|-------------|-----------------|
| T-04-05-01 | Tampering | Using `Agent.deep_copy()` instead of fresh `Agent(...)` — shares MCP tools by reference | mitigate | Grep check: `grep 'deep_copy' agents/experimental/system_health_cli.py` exits 1. Research at ARCHITECTURE.md verified the failure mode. |
| T-04-05-02 | Elevation of Privilege | Experimental agent appears in team routing and handles user traffic before validation | mitigate | Grep check: `grep 'experimental\|system_health_cli' teams/ibmi_team.py` exits 1. Acceptance criterion enforces. |
| T-04-05-03 | Tampering | Modifying `agents/system_health.py` (existing MCP agent) by accident | mitigate | Plan 05 does NOT list `agents/system_health.py` in `files_modified`. If it appears in the diff, the plan is violated. |
| T-04-05-04 | Information Disclosure | Experimental agent inherits `PRINT_ENV_ON_LOAD` and echoes IBMI_PASS | mitigate | `PRINT_ENV_ON_LOAD` is inherited from compose.yaml and is a known limitation documented in `docs/cli-agents.md` (Plan 03). v1.2+ hardening item. Accepted for R&D. |
| T-04-05-05 | Tampering | Experimental agent uses a stale AGENT_ID that clashes with MCP agent | mitigate | Grep check: `grep -q 'AGENT_ID = "ibmi-system-health-cli"'` — MUST be the `-cli` suffix. Registry `_build_agent_registry` raises `DeploymentConfigError` on duplicate keys, providing structural defense. |
| T-04-05-06 | Elevation of Privilege | `IXORA_ENABLE_EXPERIMENTAL` defaults to true everywhere including production | accept | Phase 4 is local-dev-only per CONTEXT.md. The compose.yaml default of `${IXORA_ENABLE_EXPERIMENTAL:-true}` is intentional for dev ergonomics. Production deployments must explicitly set `IXORA_ENABLE_EXPERIMENTAL=false` until v1.2 hardening. Documented in `docs/cli-agents.md`. |
</threat_model>

<verification>
- All 3 new files created in Task 1
- Registry gate added in Task 2, mirrors BUILDER pattern
- `cli.py` entry added in Task 3
- Gate-off test: registry does NOT contain experimental agent when env var unset
- Gate-on test: registry contains experimental agent when env var set
- `teams/ibmi_team.py` does NOT reference the experimental agent
- `uv run python cli.py --agent system-health-cli` launches the REPL without crashing
- `agents/system_health.py` (existing MCP agent) is unchanged
- ruff + mypy clean on all touched files
- docker compose restarted after code changes
</verification>

<success_criteria>
1. AGT-01: `agents/experimental/system_health_cli.py` exists with fresh `Agent(...)` instance, own `AGENT_ID`, `IBMiCLITools` + `health-check-sql` skill (no `deep_copy`)
2. AGT-02: `uv run python cli.py --agent system-health-cli` launches the REPL; `cli.py --list` shows the new agent
3. AGT-03: `IXORA_ENABLE_EXPERIMENTAL` gate in `app/registry.py` mirrors `IXORA_ENABLE_BUILDER`; gate-off and gate-on smoke tests pass
4. AGT-04: Experimental agent is NOT in `teams/ibmi_team.py` dependencies; grep-verified
5. Existing MCP-based `system_health_agent` is untouched
6. ruff + mypy clean on all touched files
7. `docker compose restart agentos-api` succeeds and logs show the experimental agent loaded
</success_criteria>

<output>
After completion, create `.planning/phases/04-cli-system-health-rd/04-05-experimental-agent-SUMMARY.md` documenting:
- The three new files created
- Confirmation that no deep_copy was used
- Registry gate pattern (copy the relevant lines from app/registry.py)
- Confirmation that teams/ibmi_team.py is untouched (grep output)
- Smoke test output from gate-on and gate-off runs
- Git commits touching agents/experimental/, agents/instructions/, app/registry.py, cli.py
</output>