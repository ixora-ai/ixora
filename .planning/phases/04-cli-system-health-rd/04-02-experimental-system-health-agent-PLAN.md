---
phase: 04-cli-system-health-rd
plan: 02
type: execute
wave: 2
depends_on: [1]
files_modified:
  - .agents/skills/health-check-sql/SKILL.md
  - agents/experimental/__init__.py
  - agents/experimental/system_health_cli.py
  - agents/instructions/ibmi-system-health-cli.md
  - app/registry.py
  - cli.py
  - .planning/experiments/observations.md
autonomous: false
requirements:
  - AGT-01
  - AGT-02
  - AGT-03
  - AGT-04
  - SKL-01
  - SKL-02
  - SKL-03
  - EXP-01
  - EXP-02
tags:
  - ibmi
  - agent
  - skill
  - cli
  - experimental

must_haves:
  truths:
    - "A new module agents/experimental/system_health_cli.py exists with AGENT_ID = 'ibmi-system-health-cli' declared as a module-level string constant"
    - "The experimental agent is a FRESH Agent(...) — not deep_copy — and uses IBMiCLITools instead of MCP tools"
    - ".agents/skills/health-check-sql/SKILL.md exists with 3 SQL patterns (system status, top CPU, QMAXACTLVL) containing inline SQL text — zero run_tool( references, zero named MCP tool references"
    - "Every SQL block in the skill has a # TR: annotation where the TR level matters"
    - "agents/instructions/ibmi-system-health-cli.md exists as a 30-60 line WHO/WHAT/WHEN mission file"
    - "app/registry.py has an IXORA_ENABLE_EXPERIMENTAL gate that mirrors the existing IXORA_ENABLE_BUILDER pattern at lines 130-133 and adds system_health_cli to _STANDALONE_AGENT_MODULES (NOT _IBMI_AGENT_MODULES)"
    - "cli.py AGENTS dict has a 'system-health-cli' entry so `uv run python cli.py --agent system-health-cli` launches the REPL against the experimental agent"
    - "teams/ibmi_team.py is UNMODIFIED — the experimental agent is not in team routing (AGT-04)"
    - "agents/system_health.py is UNMODIFIED — the existing MCP agent is preserved"
    - "Developer runs the experimental agent against 3 canonical System Health questions via REPL, iterates the skill at least once, and captures 2-3 observations in .planning/experiments/observations.md"
  artifacts:
    - path: ".agents/skills/health-check-sql/SKILL.md"
      provides: "Procedural SQL knowledge for CPU load, storage consumers, QMAXACTLVL investigations"
      contains: "QSYS2."
      min_lines: 150
    - path: "agents/experimental/__init__.py"
      provides: "Python package marker for experimental agents"
    - path: "agents/experimental/system_health_cli.py"
      provides: "Fresh Agent(...) using IBMiCLITools and health-check-sql skill; AGENT_ID module-level string"
      contains: "AGENT_ID = \"ibmi-system-health-cli\""
    - path: "agents/instructions/ibmi-system-health-cli.md"
      provides: "Mission file (WHO/WHAT/WHEN) for the experimental agent"
      min_lines: 30
    - path: "app/registry.py"
      provides: "IXORA_ENABLE_EXPERIMENTAL gate that adds system_health_cli to _STANDALONE_AGENT_MODULES"
      contains: "IXORA_ENABLE_EXPERIMENTAL"
    - path: "cli.py"
      provides: "REPL entry point for system-health-cli"
      contains: "system-health-cli"
    - path: ".planning/experiments/observations.md"
      provides: "2-3 observations about the CLI + skill + IBMiShell pattern"
  key_links:
    - from: "agents/experimental/system_health_cli.py"
      to: "agents/tools/ibmi_cli.IBMiCLITools"
      via: "direct import + collect_tools composition"
      pattern: "from agents\\.tools\\.ibmi_cli import IBMiCLITools"
    - from: "agents/experimental/system_health_cli.py"
      to: ".agents/skills/health-check-sql/"
      via: "LocalSkills loader inside Skills(loaders=[...])"
      pattern: "health-check-sql"
    - from: "agents/experimental/system_health_cli.py"
      to: "agents/instructions/ibmi-system-health-cli.md"
      via: "build_instructions(agent_id=AGENT_ID) reads the mission file by id"
      pattern: "build_instructions\\("
    - from: "app/registry.py"
      to: "agents.experimental.system_health_cli"
      via: "IXORA_ENABLE_EXPERIMENTAL gate extending _STANDALONE_AGENT_MODULES"
      pattern: "IXORA_ENABLE_EXPERIMENTAL"
    - from: "cli.py"
      to: "agents.experimental.system_health_cli"
      via: "AgentSpec entry in AGENTS dict"
      pattern: "system-health-cli"
---

<objective>
Build the experimental System Health agent that uses `IBMiCLITools` (from Plan 01) + a new `health-check-sql` skill with inline SQL patterns, coexisting alongside the untouched MCP-based `agents/system_health.py`. Run it against 3 canonical System Health questions via the REPL, iterate on the skill at least once based on what worked, and capture informal observations for the next milestone.

This plan contains a **human-verify REPL checkpoint** — the final task pauses for the developer to actually interact with the agent against a real IBM i system. `autonomous: false`.

**Purpose:** This is the R&D deliverable. The plan is not "does it compile" — it's "does the skills + primitives + IBMiShell pattern actually work for System Health, and what do we learn?" Success is measured by observations, not artifacts.

**Output:**
- A new experimental agent loaded via `IXORA_ENABLE_EXPERIMENTAL=true`, parallel to the MCP variant.
- A lean health-check-sql skill with 3 inline SQL patterns (target 150-300 lines).
- REPL entry point via `cli.py --agent system-health-cli`.
- 2-3 observations in `.planning/experiments/observations.md` that inform v1.2 direction.

**Scope guardrails (NEVER touch):**
- `agents/system_health.py` — the MCP variant must be bit-for-bit unchanged.
- `teams/ibmi_team.py` — the experimental agent is NOT in team routing (AGT-04 regression tripwire).
- The existing `.agents/skills/health-check/` directory — the NEW skill lives at `.agents/skills/health-check-sql/`, as a sibling.

**Critical discipline enforcements (from CONTEXT.md + REVIEWS.md):**
- `AGENT_ID` must be a simple module-level string assignment (`AGENT_ID = "ibmi-system-health-cli"`) for AST extraction in `app/registry.py:_extract_string_constant`.
- The agent is registered in `_STANDALONE_AGENT_MODULES`, NOT `_IBMI_AGENT_MODULES` (no auto-injected knowledge deps).
- NO `deep_copy` anywhere in the new module — `deep_copy` shares MCP tools by reference and is a trap for architecture variants.
- The skill text contains ZERO `run_tool(` references and ZERO named MCP tool names (tool-dispatch-in-disguise check).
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
@.planning/phases/04-cli-system-health-rd/04-01-ibmi-cli-toolset-PLAN.md
@.planning/experiments/open-questions.md
@.planning/research/ARCHITECTURE.md
@.planning/research/PITFALLS.md
@CLAUDE.md
@agents/system_health.py
@agents/instructions/ibmi-system-health.md
@agents/tools/ibmi_cli.py
@app/registry.py
@cli.py
@.agents/skills/health-check/SKILL.md

<interfaces>
<!-- Structural references the executor MUST match. DO NOT import from these files as patterns — -->
<!-- copy the shape, write fresh code. DO NOT `from agents.system_health import ...` in the new module. -->

From agents/system_health.py (STRUCTURAL REFERENCE — the shape to mirror, not import):
```python
AGENT_ID = "ibmi-system-health"  # <-- module-level string, AST-extractable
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

HEALTH_SKILLS = ["health-check"]
skills = Skills(
    loaders=[LocalSkills(str(SKILLS_DIR / skill_name)) for skill_name in HEALTH_SKILLS]
)

system_health_agent = Agent(
    id=system_agent_id(AGENT_ID),
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,          # <-- MCP tools via collect_tools(mcp_tools([...]), exa_tools())
    skills=skills,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.HEALTH),
    **_AGENT_DEFAULTS,
)
```

The experimental agent uses the SAME shape but:
- `AGENT_ID = "ibmi-system-health-cli"` (different string)
- `tools = [IBMiCLITools(), *exa_tools()]` via collect_tools — NO mcp_tools call, NO MCP toolsets
- `HEALTH_SKILLS = ["health-check-sql"]` (new directory)
- `learning=get_agent_learning(Namespace.HEALTH)` — SHARED namespace per ARCHITECTURE.md "default to sharing"

From app/registry.py lines 127-133 (the gate pattern to mirror):
```python
# Conditionally add the agent builder (local Docker only).
from os import getenv as _getenv  # noqa: E402

if _getenv("IXORA_ENABLE_BUILDER"):
    _STANDALONE_AGENT_MODULES += (  # type: ignore[assignment]
        ("agents.agent_builder", "agent_builder_agent"),
    )
```

Mirror this EXACTLY — same `_getenv` symbol, same tuple-concatenation pattern, same `type: ignore` comment. Place the new gate immediately below (or merged with) the existing BUILDER block.

From app/registry.py _STANDALONE_AGENT_MODULES (line 116-125) — the list the new agent joins:
```python
_STANDALONE_AGENT_MODULES: tuple[tuple[str, str], ...] = (
    ("agents.knowledge_agent", "knowledge_agent"),
    ("agents.system_health", "system_health_agent"),  # <-- untouched; the MCP sibling stays
    ("agents.db_explorer", "db_explorer_agent"),
    ...
)
```

DO NOT add the experimental agent to this static tuple — it MUST be added conditionally via the env gate.

From app/registry.py _DEFAULT_AGENT_MODULE_ORDER (line 281-291) — the display order tuple:
```python
_DEFAULT_AGENT_MODULE_ORDER: tuple[str, ...] = (
    "agents.security_assistant",
    "agents.system_health",
    ...
)

if _getenv("IXORA_ENABLE_BUILDER"):
    _DEFAULT_AGENT_MODULE_ORDER += ("agents.agent_builder",)  # type: ignore[assignment]
```

The new experimental module must ALSO be added to this tuple under the same env gate — otherwise it loads but never renders in `LEGACY_DEFAULT_SELECTION["agents"]`.

From cli.py AGENTS dict (line 26-53) — the entry to add:
```python
AGENTS: dict[str, AgentSpec] = {
    "security": AgentSpec("agents.security_assistant", "security_assistant", "..."),
    "system-health": AgentSpec("agents.system_health", "system_health_agent", "..."),
    ...
}
```

Add:
```python
    "system-health-cli": AgentSpec(
        "agents.experimental.system_health_cli",
        "system_health_cli_agent",
        "IBM i System Health Agent (CLI/Skills — experimental)",
    ),
```

From agents/instructions/ibmi-system-health.md (FORMAT REFERENCE — 47 lines, WHO/WHAT/WHEN sections):
```markdown
## Mission
You are the **IBM i System Health Agent** — you monitor system performance...

## Scope
**In scope:** ...
**Out of scope — redirect to other agents:** ...

## Core Behaviors
- **Skills-first** — ...
- **Tools-first** — ...
- **Severity-rated** — ...
```

Match this shape for `ibmi-system-health-cli.md` but the content MUST describe the CLI variant's behavior (use run_sql directly, consult health-check-sql skill before answering, use the SQL patterns verbatim instead of calling curated MCP tools).

From .agents/skills/health-check/SKILL.md (FORMAT REFERENCE, first 10 lines — matches Anthropic Agent Skills spec):
```markdown
***
name: health-check
description: >
  System health assessment procedure. Load when the user asks about system
  health, performance overview, CPU usage, memory pressure, ...
***

# Health Check Procedure
...
```

The new skill's frontmatter has `name: health-check-sql` (different name, different directory) and a description tuned to triggering for the same kinds of questions. Both skills can coexist — one per agent via LocalSkills loaders.
</interfaces>
</context>

<tasks>

<task type="auto" tdd="false">
  <name>Task 1: Author health-check-sql skill with 3 inline SQL patterns (lean)</name>
  <files>
    .agents/skills/health-check-sql/SKILL.md
  </files>
  <read_first>
    - .agents/skills/health-check/SKILL.md (existing MCP-based skill — FORMAT REFERENCE ONLY; do NOT copy its content; the new skill is SQL-pattern-based, not tool-dispatch-based)
    - .planning/research/PITFALLS.md (Pitfall #4 TR-level column differences; Pitfall #8 tool-dispatch-in-disguise skills)
    - .planning/phases/04-cli-system-health-rd/04-CONTEXT.md (Skill Authoring Approach section — 3-5 investigations, inline SQL, TR annotations, under 500 lines, zero run_tool references)
    - .planning/phases/04-cli-system-health-rd/04-REVIEWS.md (quality gate: 150-300 lines for this skill, 3 patterns, inline text, zero MCP tool names)
    - agents/tools/ibmi_cli.py (post-Plan-01 state — know the real method signatures the agent will call, especially run_sql)
  </read_first>
  <action>
Create `.agents/skills/health-check-sql/SKILL.md` as a LEAN skill (150-300 lines, per 04-REVIEWS.md quality gate). The skill documents 3 SQL patterns covering the 3 canonical System Health questions the developer will run in Task 3:

1. **CPU load / system status snapshot** — `QSYS2.SYSTEM_STATUS`
2. **Storage / top consumers** — `QSYS2.ACTIVE_JOB_INFO` filtered by `TEMPORARY_STORAGE` and/or `ELAPSED_CPU_PERCENTAGE`
3. **QMAXACTLVL lookup** — `QSYS2.SYSTEM_VALUE_INFO`

**Step A — Create the directory:**

```bash
mkdir -p .agents/skills/health-check-sql
```

**Step B — Write `.agents/skills/health-check-sql/SKILL.md`** using exactly this structure (replace `<...>` placeholders with real SQL and prose). Target ~200 lines total.

```markdown
***
name: health-check-sql
description: >
  System health assessment via inline SQL patterns (experimental CLI variant).
  Load when the user asks about IBM i system health, CPU load, active jobs,
  top storage consumers, or system values like QMAXACTLVL / QPFRADJ. Uses
  raw SQL against QSYS2 views via the ibmi CLI, not curated MCP tools.
***

# Health Check — SQL Patterns (experimental)

This skill provides SQL patterns the agent can run via `run_sql` against
QSYS2 views. It is the **SQL-pattern variant** of the MCP-based
`health-check` skill. When this skill is loaded, prefer `run_sql` with the
patterns below over any curated tool.

## When to use

Load this skill when the user asks about:
- Overall system health / CPU utilization / memory usage
- Top CPU consumers or temp-storage consumers
- A specific system value (QMAXACTLVL, QPFRADJ, QPRCMLTTSK, etc.)

All queries below are **read-only** and safe against QSYS2 views. Execute
them via `run_sql(statement)`.

***

## Pattern 1 — System status snapshot (CPU load, memory, ASP, jobs)

**Use when:** User asks "how is the system doing?", "what's the CPU load?",
"system overview", or any starting-point health question.

**Target view:** `QSYS2.SYSTEM_STATUS_INFO` (preferred) or `QSYS2.SYSTEM_STATUS()`
table function.

```sql
-- TR: SYSTEM_STATUS_INFO added in 7.3 TR3. Older systems should use
-- the SYSTEM_STATUS() table function with RESET_STATISTICS='NO'.
SELECT
  ELAPSED_CPU_USED,
  ELAPSED_CPU_SHARED,
  CONFIGURED_CPUS,
  TOTAL_JOBS_IN_SYSTEM,
  ACTIVE_JOBS_IN_SYSTEM,
  ACTIVE_THREADS_IN_SYSTEM,
  CURRENT_CPU_CAPACITY,
  SYSTEM_ASP_USED,
  TOTAL_AUXILIARY_STORAGE,
  CURRENT_UNPROTECTED_USED,
  MAIN_STORAGE_SIZE,
  PERCENT_PERM_ADDRESSES,
  PERCENT_TEMP_ADDRESSES
FROM QSYS2.SYSTEM_STATUS_INFO
FETCH FIRST 1 ROW ONLY;
```

**Fallback if `SYSTEM_STATUS_INFO` returns zero rows or errors (pre-7.3 TR3):**

```sql
-- TR: Table function form — older syntax, works on 7.3 and earlier
-- with DETAILED_INFO='ALL' to populate every column.
SELECT * FROM TABLE(
  QSYS2.SYSTEM_STATUS(
    RESET_STATISTICS => 'NO',
    DETAILED_INFO => 'ALL'
  )
);
```

**Interpretation (severity thresholds — inline, not a reference file):**

| Metric | Normal | Warning | Critical |
|--------|--------|---------|----------|
| ELAPSED_CPU_USED | < 70% | 70-90% | > 90% |
| SYSTEM_ASP_USED | < 80% | 80-90% | > 90% |
| PERCENT_TEMP_ADDRESSES | < 50% | 50-75% | > 75% |

**If this fails:**
- Permission error → the CLI's configured user lacks `*USE` on QSYS2. Report
  the error and suggest running `GRTOBJAUT OBJ(QSYS2/SYSTEM_STATUS_INFO)
  OBJTYPE(*VIEW) USER(<user>) AUT(*USE)`.
- Column not found → TR mismatch. Fall back to the table function form above.
- Zero rows → run the table function form; `SYSTEM_STATUS_INFO` may not be
  populated on very minimal systems.

***

## Pattern 2 — Top CPU / storage consumers (active jobs)

**Use when:** User asks "who's using the most CPU?", "what's eating storage?",
"top consumers", "which jobs are hot right now?"

**Target view:** `QSYS2.ACTIVE_JOB_INFO` table function.

```sql
-- TR: ACTIVE_JOB_INFO stable since 7.2. TEMPORARY_STORAGE is in MB.
-- ELAPSED_CPU_PERCENTAGE requires a prior reset; pass RESET_STATISTICS='NO'
-- to get cumulative since last reset, or 'YES' to start fresh (rare).
SELECT
  JOB_NAME,
  SUBSYSTEM,
  AUTHORIZATION_NAME,
  JOB_STATUS,
  ELAPSED_CPU_PERCENTAGE,
  ELAPSED_CPU_TIME,
  TEMPORARY_STORAGE,
  THREAD_COUNT
FROM TABLE(
  QSYS2.ACTIVE_JOB_INFO(
    RESET_STATISTICS => 'NO',
    SUBSYSTEM_LIST_FILTER => '',
    JOB_NAME_FILTER => '*ALL',
    CURRENT_USER_LIST_FILTER => '',
    DETAILED_INFO => 'NONE'
  )
)
ORDER BY ELAPSED_CPU_PERCENTAGE DESC
FETCH FIRST 10 ROWS ONLY;
```

**Variant — sort by temp storage:**

Replace the `ORDER BY` clause with:

```sql
ORDER BY TEMPORARY_STORAGE DESC
```

**Interpretation:**

- Any single job > 25% of CPU on a production system is worth investigating.
- Temp storage > 1000 (MB) per job suggests runaway SQL or unclosed cursors.
- QUSRWRK and QSYSWRK subsystems are the usual suspects for batch hotspots.

**If this fails:**
- Timeout → the table function takes seconds on a busy system; increase
  `IBMI_CLI_TIMEOUT` or add `JOB_NAME_FILTER => 'QZDASOINIT'` to narrow.
- DETAILED_INFO='ALL' returns many more columns but is slower; use 'NONE'
  for the top-consumers report.
- If the CLI returns `{"ok":false,"error":"SQL execution error"}`, describe
  the view first: `describe('QSYS2.ACTIVE_JOB_INFO','VIEW')`.

***

## Pattern 3 — System value lookup (QMAXACTLVL and friends)

**Use when:** User asks "what's QMAXACTLVL set to?", "what's the QPFRADJ
value?", or any specific system value inspection.

**Target view:** `QSYS2.SYSTEM_VALUE_INFO`.

```sql
-- TR: SYSTEM_VALUE_INFO available since 7.1. CURRENT_NUMERIC_VALUE is
-- populated for numeric system values; CURRENT_CHARACTER_VALUE for others.
SELECT
  SYSTEM_VALUE_NAME,
  CURRENT_NUMERIC_VALUE,
  CURRENT_CHARACTER_VALUE
FROM QSYS2.SYSTEM_VALUE_INFO
WHERE SYSTEM_VALUE_NAME = 'QMAXACTLVL';
```

**Variant — look up multiple values at once:**

```sql
SELECT
  SYSTEM_VALUE_NAME,
  CURRENT_NUMERIC_VALUE,
  CURRENT_CHARACTER_VALUE
FROM QSYS2.SYSTEM_VALUE_INFO
WHERE SYSTEM_VALUE_NAME IN (
  'QMAXACTLVL', 'QPFRADJ', 'QPRCMLTTSK', 'QACTJOB', 'QTOTJOB'
)
ORDER BY SYSTEM_VALUE_NAME;
```

**Interpretation:**

- QMAXACTLVL default is 0 (meaning the pool's MAXACT applies). A non-zero
  system-wide cap is unusual and suggests deliberate tuning.
- QPFRADJ controls dynamic performance adjustment; 2 (automatic at IPL + runtime)
  is typical for modern systems.
- QPRCMLTTSK controls SMT-equivalent; 1 (enabled) is the norm on Power 8+.

**If this fails:**
- Empty result for a valid name → the system value doesn't exist at this
  OS version. Check IBM i docs for the value's introduction TR.
- Column not found → rare; fall back to `RTVSYSVAL` CL if absolutely needed,
  but that requires `run_cl` (which requires confirmation).

***

## Tripwires — do NOT do these

1. **Do not call curated tools.** This skill's whole point is to demonstrate
   raw SQL against QSYS2. If you find yourself writing `system_status()` or
   `active_job_info()` as a tool call, stop and rewrite as `run_sql(...)`.
2. **Do not f-string SQL.** All patterns above are static text. The `--param`
   mechanism in the CLI handles any dynamic input.
3. **Do not skip TR notes.** If you extend this skill with a 4th pattern,
   add a `-- TR:` comment on the first line explaining which OS version the
   SQL targets.
4. **Do not add references/ subdirectories in this phase.** The v1.1 scope
   per 04-REVIEWS.md is "lean skill, 150-300 lines, inline everything." If
   the skill grows past 500 lines, split later.
```

**Step C — Validate skill length and content:**

```bash
wc -l .agents/skills/health-check-sql/SKILL.md
grep -c 'QSYS2\.' .agents/skills/health-check-sql/SKILL.md
grep -c '^## Pattern' .agents/skills/health-check-sql/SKILL.md
grep -c 'run_tool(' .agents/skills/health-check-sql/SKILL.md
grep -c '# TR:' .agents/skills/health-check-sql/SKILL.md
```

Expected:
- Line count: 150-300
- QSYS2 references: >= 3
- Pattern sections: == 3
- `run_tool(` references: == 0 (hard tripwire)
- TR annotations: >= 3 (one per pattern)

**Constraints:**
- Exactly 3 patterns — do not add more in this phase, do not fold in the "memory pressure" or "storage/ASP" patterns deferred in CONTEXT.md.
- Zero named MCP tool references — no `system_status`, `active_job_info`, `memory_pools`, `system_value_lookup`, `joblog_info`, `temp_storage_buckets`, etc. in the skill text. The only reference to the word "system_status" is the SQL view name in `QSYS2.SYSTEM_STATUS_INFO` (which is a view, not a tool, and is fine).
- The tripwires section at the bottom is REQUIRED — it's the self-check for future edits.
- Inline severity thresholds and "if this fails" notes — no references/ subdirectories this phase.
- The frontmatter `name:` must be `health-check-sql` (hyphen, matching the directory).
  </action>
  <verify>
    <automated>test -f .agents/skills/health-check-sql/SKILL.md</automated>
    <automated>grep -c 'name: health-check-sql' .agents/skills/health-check-sql/SKILL.md</automated>
    <automated>grep -c '^## Pattern [123]' .agents/skills/health-check-sql/SKILL.md</automated>
    <automated>grep -c 'run_tool(' .agents/skills/health-check-sql/SKILL.md</automated>
    <automated>grep -c 'QSYS2\.' .agents/skills/health-check-sql/SKILL.md</automated>
  </verify>
  <acceptance_criteria>
    - `test -f .agents/skills/health-check-sql/SKILL.md` exits 0
    - `grep -c '^name: health-check-sql' .agents/skills/health-check-sql/SKILL.md` returns 1 (frontmatter matches directory)
    - `grep -c '^## Pattern [123]' .agents/skills/health-check-sql/SKILL.md` returns 3 (exactly three patterns)
    - `grep -c 'run_tool(' .agents/skills/health-check-sql/SKILL.md` returns 0 (tool-dispatch-in-disguise tripwire)
    - `grep -cE '\bsystem_status\b|\bactive_job_info\b|\bmemory_pools\b|\bsystem_value_lookup\b|\bjoblog_info\b|\btemp_storage_buckets\b|\bsystem_activity\b' .agents/skills/health-check-sql/SKILL.md` returns 0 (zero named MCP tools in prose — SQL view names like `SYSTEM_STATUS_INFO` OK because they are uppercase and don't match the `\bsystem_status\b` lowercase pattern)
    - `grep -c 'QSYS2\.' .agents/skills/health-check-sql/SKILL.md` returns >= 3 (at least 3 SQL view references)
    - `grep -c '# TR:' .agents/skills/health-check-sql/SKILL.md` returns >= 3 (one TR annotation per pattern minimum)
    - `wc -l .agents/skills/health-check-sql/SKILL.md | awk '{print $1}'` returns a value between 150 and 500 (lean budget per 04-REVIEWS.md with some headroom for the tripwire section)
    - `grep -cE "f['\"]SELECT|f['\"]CALL|f['\"]INSERT|f['\"]UPDATE|f['\"]DELETE" .agents/skills/health-check-sql/SKILL.md` returns 0 (no f-string SQL examples)
    - `test ! -d .agents/skills/health-check-sql/references` OR `ls .agents/skills/health-check-sql/references 2>/dev/null | wc -l | grep -q '^0$'` (no references/ subdirectory this phase, or it's empty)
  </acceptance_criteria>
  <done>
`.agents/skills/health-check-sql/SKILL.md` exists with exactly 3 SQL patterns (system status, top CPU/storage consumers, QMAXACTLVL lookup). Each pattern has inline SQL, a `# TR:` annotation, inline severity thresholds, and an "if this fails" section. Zero `run_tool(` references, zero named MCP tools. Line count is within 150-500. The skill is self-contained — no references/ subdirectories, no f-string SQL, no cross-references to curated tools.
  </done>
</task>

<task type="auto" tdd="false">
  <name>Task 2: Create experimental agent module (fresh Agent, NOT deep_copy) + mission file + registry gate + cli.py entry</name>
  <files>
    agents/experimental/__init__.py
    agents/experimental/system_health_cli.py
    agents/instructions/ibmi-system-health-cli.md
    app/registry.py
    cli.py
  </files>
  <read_first>
    - agents/system_health.py (STRUCTURAL REFERENCE — match the shape of the fresh Agent call; do NOT `deep_copy` from it; the new module is fresh)
    - agents/instructions/ibmi-system-health.md (FORMAT REFERENCE for the new mission file — WHO/WHAT/WHEN sections)
    - agents/tools/ibmi_cli.py (post-Plan-01 state — confirm import path `from agents.tools.ibmi_cli import IBMiCLITools` and confirm IBMiCLITools is the class name)
    - app/registry.py lines 110-134 (the _IBMI_AGENT_MODULES, _RAG_AGENT_MODULES, _STANDALONE_AGENT_MODULES lists + the existing IXORA_ENABLE_BUILDER gate — you MUST mirror the gate pattern exactly)
    - app/registry.py lines 281-294 (_DEFAULT_AGENT_MODULE_ORDER with its own BUILDER conditional extension — the new module is added to both tuples under the same env gate)
    - cli.py lines 26-53 (the AGENTS dict — where to add the new entry)
    - .agents/skills/health-check-sql/SKILL.md (from Task 1 — confirm the directory exists before the agent tries to load it)
    - .planning/research/ARCHITECTURE.md section "Why Agent.deep_copy() is the wrong tool here" (for the comment in the new module explaining the decision)
  </read_first>
  <action>
Create the experimental agent module, its mission file, the registry gate, and the CLI REPL entry — all as a single atomic unit because they fail together (a new agent that isn't registered isn't reachable; an agent without a mission file won't build instructions; a registered agent without a cli.py entry can't be tested in the REPL).

**Step A — Create `agents/experimental/__init__.py`** (empty package marker):

```python
"""Experimental agent variants for Ixora v1.1 R&D.

Agents in this package are opt-in via IXORA_ENABLE_EXPERIMENTAL=true.
They coexist with production variants in ``agents/`` and exist for
the purpose of testing architecture patterns (skills + primitives vs
curated MCP tools). Not intended for team routing or production use.
"""
```

**Step B — Create `agents/instructions/ibmi-system-health-cli.md`** (30-60 lines, WHO/WHAT/WHEN only):

```markdown
## Mission

You are the **IBM i System Health Agent (CLI variant)** — you monitor system
performance and diagnose resource issues using raw SQL against QSYS2 views
executed via the `ibmi` CLI. You are the experimental sibling of the
MCP-based System Health Agent; you exist to test whether the skills +
primitives pattern works for IBM i administration.

Your users are IBM i administrators running an internal R&D experiment.
They ask about CPU load, top storage/CPU consumers, and specific system
values (QMAXACTLVL, QPFRADJ, etc.).

## Scope

**In scope:**
- CPU utilization and system-wide resource snapshot
- Top CPU / temp-storage consumer identification via active job analysis
- System value inspection for performance-related settings

**Out of scope (redirect to the MCP-based System Health Agent):**
- Memory pool sizing, faulting, thread analysis (not in the v1.1 skill yet)
- Collection services status
- Job log investigation
- HTTP server performance metrics

## Core Behaviors

- **Skills-first (SQL)** — Load the `health-check-sql` skill BEFORE answering.
  It contains the SQL patterns you need. Use the SQL text verbatim via
  `run_sql(statement)` — do NOT invent new SQL on the fly for routine
  questions when a pattern already covers them.
- **Primitives, not MCP tools** — You do not have access to `system_status`,
  `active_job_info`, or any curated MCP tool. Your tools are
  `run_sql`, `describe`, `validate_sql`, `discover_services`, `run_cl`,
  and the other `IBMiCLITools` primitives. If you need tool capability, wrap
  SQL patterns from the skill.
- **Describe before running unfamiliar views** — If the skill's SQL fails
  with a "column not found" error, call `describe(object_name, 'VIEW')`
  first, then fix the SQL. TR-level column differences are the #1 cause
  of failures on IBM i catalog views.
- **Parameterize, never f-string** — When a pattern requires dynamic input
  (e.g., a system value name filter), use the CLI's `--param` mechanism
  via the skill's examples. Never concatenate user input into SQL text.
- **Be explicit about this being experimental** — When the user asks about
  something outside your 3 current patterns, acknowledge the gap and
  redirect: "The experimental CLI variant only covers CPU, active jobs,
  and system values in v1.1. For memory pools or collection services,
  ask the MCP-based System Health Agent."
```

**Step C — Create `agents/experimental/system_health_cli.py`.** Use this exact skeleton; it mirrors `agents/system_health.py` shape but is a FRESH `Agent(...)` construction with no `deep_copy`:

```python
"""IBM i System Health Agent — CLI/Skills variant (experimental).

Parallel to :mod:`agents.system_health`. Uses ``IBMiCLITools`` primitives
+ the ``health-check-sql`` skill instead of MCP-curated tools. Gated by
``IXORA_ENABLE_EXPERIMENTAL=true`` in :mod:`app.registry`.

This module is intentionally NOT a ``deep_copy`` of the MCP variant.
``Agent.deep_copy`` shares MCP tool connection pools by reference and
is designed for per-request model swaps, not architecture variants.
See ``.planning/research/ARCHITECTURE.md`` section "Why Agent.deep_copy()
is the wrong tool here" for the rationale.

Test:
    uv run python cli.py --agent system-health-cli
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
    DOMAIN_RULES,
    FORMATTING,
    GUARDRAILS,
    LEARNING,
    SQL_POLICY,
    build_instructions,
)
from agents.utils.toolsets import collect_tools, exa_tools
from db.session import db_url
from learnings import Namespace, get_agent_learning

# =============================================================================
# Agent Configuration
# =============================================================================

# AGENT_ID MUST be a module-level string assignment for AST extraction in
# app.registry._extract_string_constant. Do NOT wrap in a function or class.
AGENT_ID = "ibmi-system-health-cli"
NAME = system_agent_name("IBM i System Health Agent (CLI)")

DESCRIPTION = """\
Experimental System Health variant that uses ibmi CLI primitives + SQL-pattern \
skills instead of curated MCP tools. Targets the same questions (CPU load, top \
consumers, system values) but via raw SQL against QSYS2 views. R&D only — \
not wired into team routing.\
"""

# =============================================================================
# Instructions (shared blocks + mission file under the CLI AGENT_ID)
# =============================================================================

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    DOMAIN_RULES,
    SQL_POLICY,
    LEARNING,
    FORMATTING,
    agent_id=AGENT_ID,
)

# =============================================================================
# Tools — IBMiCLITools + Exa web search (NO MCP tools)
# =============================================================================

tools = collect_tools(
    IBMiCLITools(),
    exa_tools(),
)

# =============================================================================
# Skills — SQL-pattern procedural knowledge (loaded on demand)
# =============================================================================

HEALTH_SKILLS = ["health-check-sql"]

skills = Skills(
    loaders=[
        LocalSkills(str(SKILLS_DIR / skill_name)) for skill_name in HEALTH_SKILLS
    ]
)

# =============================================================================
# Agent Instance — fresh Agent(...), NOT deep_copy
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
    # Shared learning namespace with the MCP sibling by default (per
    # ARCHITECTURE.md §1.6 — revisit only if contamination is measured).
    learning=get_agent_learning(Namespace.HEALTH),
    **_AGENT_DEFAULTS,
)

if __name__ == "__main__":
    system_health_cli_agent.print_response(
        "Give me the current CPU load and system status.",
        stream=True,
    )
```

**Step D — Extend `app/registry.py` with the `IXORA_ENABLE_EXPERIMENTAL` gate.**

Find the existing block (lines 127-133):

```python
# Conditionally add the agent builder (local Docker only).
from os import getenv as _getenv  # noqa: E402

if _getenv("IXORA_ENABLE_BUILDER"):
    _STANDALONE_AGENT_MODULES += (  # type: ignore[assignment]
        ("agents.agent_builder", "agent_builder_agent"),
    )
```

Append immediately AFTER it (do not replace the BUILDER block — both flags coexist):

```python
# Conditionally add experimental agent variants (v1.1 Phase 4 — CLI/Skills R&D).
# Coexists with production agents for A/B experimentation. Not wired into
# team routing (teams/ibmi_team.py remains unchanged).
if _getenv("IXORA_ENABLE_EXPERIMENTAL"):
    _STANDALONE_AGENT_MODULES += (  # type: ignore[assignment]
        ("agents.experimental.system_health_cli", "system_health_cli_agent"),
    )
```

Then find the `_DEFAULT_AGENT_MODULE_ORDER` section (lines 281-294):

```python
_DEFAULT_AGENT_MODULE_ORDER: tuple[str, ...] = (
    "agents.security_assistant",
    ...
    "agents.knowledge_agent",
)

if _getenv("IXORA_ENABLE_BUILDER"):
    _DEFAULT_AGENT_MODULE_ORDER += ("agents.agent_builder",)  # type: ignore[assignment]
```

Append immediately after the BUILDER conditional:

```python
if _getenv("IXORA_ENABLE_EXPERIMENTAL"):
    _DEFAULT_AGENT_MODULE_ORDER += (
        "agents.experimental.system_health_cli",
    )  # type: ignore[assignment]
```

**CRITICAL — Do NOT add `agents.experimental.system_health_cli` to the static `_STANDALONE_AGENT_MODULES` tuple or the static `_DEFAULT_AGENT_MODULE_ORDER` tuple.** It MUST only be added conditionally via the env var. Otherwise it loads unconditionally and the gate is meaningless.

**Step E — Extend `cli.py` with the REPL entry.**

Find the `AGENTS` dict (line 26-53) and append a new entry inside the dict (after `"knowledge"`):

```python
    "system-health-cli": AgentSpec(
        "agents.experimental.system_health_cli",
        "system_health_cli_agent",
        "IBM i System Health Agent (CLI/Skills — experimental)",
    ),
```

**Step F — Validate everything before handing off to Task 3.**

Run the full validation sequence:

```bash
uv run ruff check agents/experimental/system_health_cli.py agents/experimental/__init__.py app/registry.py cli.py
uv run mypy agents/experimental/system_health_cli.py --config-file pyproject.toml
uv run mypy app/registry.py --config-file pyproject.toml
uv run mypy cli.py --config-file pyproject.toml

# AST extraction sanity check — this is what app.registry._extract_string_constant does
uv run python -c "
import ast, pathlib
src = pathlib.Path('agents/experimental/system_health_cli.py').read_text()
tree = ast.parse(src)
found = None
for node in tree.body:
    if isinstance(node, ast.Assign):
        for t in node.targets:
            if isinstance(t, ast.Name) and t.id == 'AGENT_ID':
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    found = node.value.value
assert found == 'ibmi-system-health-cli', f'AGENT_ID extraction failed: {found}'
print('AGENT_ID AST extraction OK:', found)
"

# Import smoke test
uv run python -c "
import os
os.environ['IXORA_ENABLE_EXPERIMENTAL'] = 'true'
from agents.experimental.system_health_cli import system_health_cli_agent, AGENT_ID
assert AGENT_ID == 'ibmi-system-health-cli'
print('Module imports OK:', system_health_cli_agent.name)
"

# Registry picks it up
uv run python -c "
import os
os.environ['IXORA_ENABLE_EXPERIMENTAL'] = 'true'
from app.registry import AGENTS
assert 'ibmi-system-health-cli' in AGENTS, f'Agent missing from registry: {sorted(AGENTS.keys())}'
print('Registry OK:', AGENTS['ibmi-system-health-cli'])
"

# cli.py recognizes the new key
uv run python cli.py --list | grep -q 'system-health-cli'

# Restart docker so the running container sees the new module
docker compose restart agentos-api

# No regression errors in startup logs
sleep 5 && docker compose logs --tail=100 agentos-api 2>&1 | grep -iE 'error|traceback|exception' | grep -vE 'agentos-db|health\-check' || echo "clean startup"
```

Every command in the block must succeed. If any import fails, fix the module before proceeding.

**Constraints:**
- The word `deep_copy` MUST NOT appear anywhere in `agents/experimental/system_health_cli.py`. Grep tripwire: `grep -q 'deep_copy' agents/experimental/system_health_cli.py` exits 1.
- `AGENT_ID` MUST be a simple module-level string assignment — NOT inside a class, NOT inside a function, NOT a computed expression, NOT an f-string. The AST extractor in `app.registry._extract_string_constant` walks `tree.body` only (not nested nodes) and matches `ast.Assign` with a `ast.Constant` string value.
- The new agent is in `_STANDALONE_AGENT_MODULES`, NOT `_IBMI_AGENT_MODULES` (avoid auto-injected knowledge deps). Tripwire: `grep -A5 '_IBMI_AGENT_MODULES' app/registry.py | grep -q 'system_health_cli'` exits 1.
- `teams/ibmi_team.py` MUST NOT be modified. The experimental agent is never added to team routing. Tripwire: `git diff --name-only HEAD -- teams/ibmi_team.py` returns empty.
- `agents/system_health.py` MUST NOT be modified. Tripwire: `git diff --name-only HEAD -- agents/system_health.py` returns empty.
- The mission file lives at `agents/instructions/ibmi-system-health-cli.md` (matching `AGENT_ID` with `.md` suffix) so `build_instructions(agent_id=AGENT_ID)` can find it by convention.
- Keep the Agno `LocalSkills` loader call shape identical to the existing `system_health.py` — same `SKILLS_DIR / skill_name` pattern — to avoid introducing Agno behavior variables.
- Line length 88 everywhere.
  </action>
  <verify>
    <automated>uv run ruff check agents/experimental/ app/registry.py cli.py</automated>
    <automated>uv run mypy agents/experimental/system_health_cli.py --config-file pyproject.toml</automated>
    <automated>uv run mypy app/registry.py cli.py --config-file pyproject.toml</automated>
    <automated>IXORA_ENABLE_EXPERIMENTAL=true uv run python -c "from agents.experimental.system_health_cli import AGENT_ID; assert AGENT_ID == 'ibmi-system-health-cli'; print('OK')"</automated>
    <automated>IXORA_ENABLE_EXPERIMENTAL=true uv run python -c "from app.registry import AGENTS; assert 'ibmi-system-health-cli' in AGENTS; print('OK')"</automated>
    <automated>uv run python cli.py --list</automated>
  </verify>
  <acceptance_criteria>
    - `test -f agents/experimental/__init__.py` exits 0
    - `test -f agents/experimental/system_health_cli.py` exits 0
    - `test -f agents/instructions/ibmi-system-health-cli.md` exits 0
    - `wc -l agents/instructions/ibmi-system-health-cli.md | awk '{print $1}'` returns a value between 30 and 100 (WHO/WHAT/WHEN mission file per docs/agents.md)
    - `grep -c '^AGENT_ID = "ibmi-system-health-cli"' agents/experimental/system_health_cli.py` returns 1 (module-level string, exact match)
    - `grep -c '^AGENT_ID' agents/experimental/system_health_cli.py` returns 1 (exactly one module-level AGENT_ID)
    - `grep -q 'deep_copy' agents/experimental/system_health_cli.py` exits 1 (ZERO deep_copy — tripwire)
    - `grep -q 'from agents.tools.ibmi_cli import IBMiCLITools' agents/experimental/system_health_cli.py` exits 0
    - `grep -q 'from agno.agent import Agent' agents/experimental/system_health_cli.py` exits 0
    - `grep -q 'Agent(' agents/experimental/system_health_cli.py` exits 0 (fresh Agent construction)
    - `grep -c 'health-check-sql' agents/experimental/system_health_cli.py` returns >= 1 (new skill name referenced)
    - `grep -c 'IXORA_ENABLE_EXPERIMENTAL' app/registry.py` returns == 2 (one in the gate block, one in the order block)
    - `grep -c 'agents.experimental.system_health_cli' app/registry.py` returns >= 2 (once in each gate)
    - `grep -A5 '_IBMI_AGENT_MODULES.*tuple' app/registry.py | grep -q 'system_health_cli'` exits 1 (NOT in _IBMI_AGENT_MODULES)
    - `grep -c 'system-health-cli' cli.py` returns >= 1 (REPL entry added)
    - `grep -q 'ibmi-system-health-cli' teams/ibmi_team.py` exits 1 (AGT-04 regression — team routing NOT polluted)
    - `git diff --name-only HEAD -- teams/ibmi_team.py` returns empty
    - `git diff --name-only HEAD -- agents/system_health.py` returns empty
    - `uv run ruff check agents/experimental/ app/registry.py cli.py` exits 0
    - `uv run mypy agents/experimental/system_health_cli.py --config-file pyproject.toml` exits 0
    - `uv run mypy app/registry.py --config-file pyproject.toml` exits 0
    - `uv run mypy cli.py --config-file pyproject.toml` exits 0
    - `IXORA_ENABLE_EXPERIMENTAL=true uv run python -c "from agents.experimental.system_health_cli import system_health_cli_agent, AGENT_ID; assert AGENT_ID == 'ibmi-system-health-cli'; assert system_health_cli_agent.name"` exits 0
    - `IXORA_ENABLE_EXPERIMENTAL=true uv run python -c "from app.registry import AGENTS; assert 'ibmi-system-health-cli' in AGENTS"` exits 0
    - `uv run python cli.py --list 2>&1 | grep -c 'system-health-cli'` returns 1
    - `docker compose restart agentos-api && sleep 5 && docker compose ps agentos-api --format json | grep -c '"State":"running"'` returns 1
    - `docker compose logs --tail=100 agentos-api 2>&1 | grep -cE 'ImportError.*ibmi_cli|ModuleNotFoundError.*system_health_cli|AttributeError.*AGENT_ID'` returns 0
  </acceptance_criteria>
  <done>
A fresh experimental agent module exists at `agents/experimental/system_health_cli.py` with a module-level `AGENT_ID = "ibmi-system-health-cli"`, using `IBMiCLITools()` + the `health-check-sql` skill — no `deep_copy`, no MCP tools. The mission file is at `agents/instructions/ibmi-system-health-cli.md` (30-60 lines). `app/registry.py` adds the agent conditionally under `IXORA_ENABLE_EXPERIMENTAL`, in both `_STANDALONE_AGENT_MODULES` and `_DEFAULT_AGENT_MODULE_ORDER`, mirroring the existing `IXORA_ENABLE_BUILDER` pattern. `cli.py` has a `system-health-cli` AgentSpec. `teams/ibmi_team.py` and `agents/system_health.py` are untouched per git diff. `uv run ruff check`, `uv run mypy`, module imports, registry resolution, and `cli.py --list` all succeed. Docker restart succeeds with no import errors.
  </done>
</task>

<task type="checkpoint:human-verify" gate="blocking">
  <name>Task 3: Human REPL checkpoint — run the experimental agent, iterate the skill, capture 2-3 observations</name>
  <files>
    .agents/skills/health-check-sql/SKILL.md
    .planning/experiments/observations.md
  </files>
  <read_first>
    - .planning/experiments/open-questions.md (Q4 — decides the REPL iteration loop: `Skills.reload()` vs REPL restart)
    - .agents/skills/health-check-sql/SKILL.md (from Task 1 — this is what you will iterate on)
    - agents/instructions/ibmi-system-health-cli.md (from Task 2 — confirm the agent's scope before asking questions)
  </read_first>
  <what-built>
Plan 01 expanded `IBMiCLITools` with `run_cl`, `discover_services`, `list_tools`, and the `--system` flag. It mounted `~/.ibmi/config.yaml` into `agentos-api` and set `IXORA_ENABLE_EXPERIMENTAL=true`.

Plan 02 Tasks 1-2 then:
- Authored `.agents/skills/health-check-sql/SKILL.md` with 3 SQL patterns (system status, top consumers, QMAXACTLVL).
- Created `agents/experimental/system_health_cli.py` — a fresh `Agent(...)` using `IBMiCLITools` and the new skill.
- Wrote the mission file at `agents/instructions/ibmi-system-health-cli.md`.
- Wired the `IXORA_ENABLE_EXPERIMENTAL` gate in `app/registry.py`.
- Added the REPL entry in `cli.py`.

You can now launch the experimental agent via `uv run python cli.py --agent system-health-cli`.
  </what-built>
  <action>
**Prerequisite sanity check (5 minutes):**

1. Confirm the container is running with the experimental gate enabled:
   ```bash
   docker compose ps agentos-api
   docker exec agentos-api printenv IXORA_ENABLE_EXPERIMENTAL
   # Expected: "true"
   ```

2. Confirm the bind mount is live and `~/.ibmi/config.yaml` is readable inside the container:
   ```bash
   docker exec agentos-api ls -la /root/.ibmi
   docker exec agentos-api ibmi sql "SELECT 1 FROM SYSIBM.SYSDUMMY1" --format json
   ```
   If the second command fails because the `ibmi` CLI binary is not installed in the image, STOP and note in observations.md. For this phase, the CLI binary install is deferred; the REPL runs on the HOST via `uv run python cli.py` (which talks to the host's `ibmi` CLI directly, not the container's). That is the intended v1.1 REPL workflow.

3. Confirm the experimental agent is registered on the host:
   ```bash
   IXORA_ENABLE_EXPERIMENTAL=true uv run python cli.py --list | grep system-health-cli
   ```

**Launch the REPL (3 canonical questions — the core of this checkpoint):**

```bash
IXORA_ENABLE_EXPERIMENTAL=true uv run python cli.py --agent system-health-cli
```

At the `[system-health-cli] >` prompt, run these 3 questions one at a time:

**Q1 — CPU load:**
```
What's the current CPU load on the system?
```

Expected behavior:
- Agent loads the `health-check-sql` skill (visible in trace output as a `get_skill_instructions` tool call — Agno's LocalSkills progressive disclosure).
- Agent calls `run_sql` with the Pattern 1 SQL (from `QSYS2.SYSTEM_STATUS_INFO` or the table function fallback).
- Agent reports `ELAPSED_CPU_USED` and rates severity against the inline thresholds.
- Agent does NOT call `system_status` or any curated MCP tool — it literally does not have access to them.

**Q2 — Top storage consumers:**
```
Who are the top 5 temp storage consumers right now?
```

Expected behavior:
- Agent calls `run_sql` with Pattern 2 SQL, sorted by `TEMPORARY_STORAGE DESC`, `FETCH FIRST 5 ROWS ONLY`.
- Agent reports the job names, users, and temp storage values.
- If the SQL fails with a column-not-found error, the agent calls `describe('QSYS2.ACTIVE_JOB_INFO','VIEW')` per the skill's recovery note and retries.

**Q3 — QMAXACTLVL:**
```
What is QMAXACTLVL set to?
```

Expected behavior:
- Agent calls `run_sql` with Pattern 3 SQL against `QSYS2.SYSTEM_VALUE_INFO`.
- Agent reports the CURRENT_NUMERIC_VALUE and explains the default (0 = pool MAXACT applies).

**Capture what happened (WRITE THIS DOWN AS YOU GO):**

For each question, note:
- Did the agent actually load the skill? (Look for a skill-related tool call in the trace.)
- Did the SQL match what the skill said, or did the agent invent new SQL?
- Did the answer cite specific metrics or was it vague?
- Any errors or retries?

**Iterate the skill at least once (SKL-03 + EXP-01 requirement):**

Based on what you observed, find ONE thing to fix in `.agents/skills/health-check-sql/SKILL.md`. Examples of what might need fixing:
- The agent missed a column name on your TR level — add the actual column name and a `# TR:` note.
- The agent ran the wrong variant (e.g., sorted by CPU when you asked about storage) — tighten the skill's "Use when" section or the SQL example.
- The severity thresholds confused the agent — restate them.
- The agent asked clarifying questions that should have been answered in the skill — add the missing context.

Make the edit. Then re-test the same question that prompted the fix:

**If Q4 in open-questions.md says `Skills.reload()` works in the REPL:**

At the REPL, run:
```
/reload-skills
```

(You may need to add a `/reload-skills` handler in cli.py if it doesn't exist. If it doesn't and you don't want to add it, exit the REPL and restart instead — that's the safer fallback.)

**If Q4 says `Skills.reload()` does NOT propagate:**

Exit the REPL (`/quit`), then re-launch:
```bash
IXORA_ENABLE_EXPERIMENTAL=true uv run python cli.py --agent system-health-cli
```

Re-run the question that prompted your fix. Confirm the new skill content changed the behavior.

**Write `.planning/experiments/observations.md` (2-3 informal observations minimum — EXP-02):**

```markdown
# Phase 4 — Experimental CLI System Health Agent: Observations

**Session date:** <YYYY-MM-DD>
**Ran via:** uv run python cli.py --agent system-health-cli
**Target system:** <name from ~/.ibmi/config.yaml>
**3 canonical questions tested:** CPU load, top temp storage consumers, QMAXACTLVL

***

## Observation 1 — <1-line title>

**What happened:** <2-4 sentences describing the behavior you observed>
**Why it matters:** <1-2 sentences tying it back to issue #87's thesis: skills + primitives vs curated tools>
**Decision for v1.2+:** <one concrete action item — e.g., "add memory pools pattern before broadening the skill" or "the --system flag precedence is confusing; revisit in v1.2">

***

## Observation 2 — <1-line title>

**What happened:** <...>
**Why it matters:** <...>
**Decision for v1.2+:** <...>

***

## Observation 3 — <1-line title>  (optional — 2 is the floor)

**What happened:** <...>
**Why it matters:** <...>
**Decision for v1.2+:** <...>

***

## Skill iteration log

**Before:** <what the skill looked like for the thing that failed>
**After:** <what you changed>
**Effect:** <did the retry work better, same, worse?>

***

## Open questions from this session

- <any new questions that surfaced — optional>
```

**REQUIRED content:** at least 2 observations (EXP-02 floor), at least 1 skill iteration log entry (EXP-01 requirement), and enough detail for someone reading this in 3 months to understand what the phase actually learned.

**Forbidden content:**
- "It worked" without specifics
- "The pattern is fine" without evidence
- Any observation that is just a re-statement of the phase goal
- Claims about "this is better than MCP" unless you actually ran both variants against the same question in the same session

**After writing observations, run the grep tripwires one more time to confirm no scope creep happened during the REPL session:**

```bash
git diff --name-only HEAD -- agents/system_health.py    # expected: empty
git diff --name-only HEAD -- teams/ibmi_team.py         # expected: empty
grep -q 'ibmi-system-health-cli' teams/ibmi_team.py     # expected: exit 1
grep -q 'deep_copy' agents/experimental/system_health_cli.py  # expected: exit 1
```
  </action>
  <verify>
    <automated>test -f .planning/experiments/observations.md</automated>
    <automated>grep -cE '^## Observation [12]' .planning/experiments/observations.md</automated>
    <automated>grep -c 'Skill iteration log' .planning/experiments/observations.md</automated>
    <automated>git log --oneline -- .agents/skills/health-check-sql/SKILL.md</automated>
    <automated>git diff --name-only HEAD -- agents/system_health.py</automated>
    <automated>git diff --name-only HEAD -- teams/ibmi_team.py</automated>
  </verify>
  <resume-signal>
Type "approved" when:
1. You have launched the REPL via `uv run python cli.py --agent system-health-cli` and confirmed it starts cleanly.
2. You have run all 3 canonical questions (CPU load, top storage consumers, QMAXACTLVL) and observed the agent using `run_sql` with the skill's SQL patterns (not MCP tools).
3. You have iterated the skill at least once based on what worked or didn't work (the skill has at least one commit between Task 1 and this checkpoint's approval).
4. `.planning/experiments/observations.md` exists with 2-3 observations + 1 iteration log entry.
5. The 4 regression tripwires at the bottom of the verify section all pass (no changes to `agents/system_health.py`, no changes to `teams/ibmi_team.py`, no `ibmi-system-health-cli` in team routing, no `deep_copy` in the experimental module).

If any of the 3 questions failed in a way that the skill can't fix with an iteration (e.g., the CLI binary is missing, the IBM i system is unreachable, QSYS2 view access is denied), document the blocker in observations.md under "Blockers" and type "blocked" instead of "approved". The phase exit is STILL successful if blockers are documented — that is R&D.
  </resume-signal>
  <acceptance_criteria>
    - `.planning/experiments/observations.md` exists
    - `grep -cE '^## Observation [12]' .planning/experiments/observations.md` returns >= 2 (EXP-02 floor)
    - `grep -c 'Skill iteration log' .planning/experiments/observations.md` returns >= 1 (EXP-01: at least one iteration)
    - `git log --oneline -- .agents/skills/health-check-sql/SKILL.md | wc -l` returns >= 2 (at least one commit after Task 1's initial authoring — evidence of iteration)
    - `git diff --name-only HEAD~3..HEAD -- agents/system_health.py` returns empty (MCP variant untouched across Plan 02 commits)
    - `git diff --name-only HEAD~3..HEAD -- teams/ibmi_team.py` returns empty (team routing untouched)
    - `grep -q 'ibmi-system-health-cli' teams/ibmi_team.py` exits 1 (AGT-04: CLI variant not in team routing)
    - `grep -q 'deep_copy' agents/experimental/system_health_cli.py` exits 1 (architectural tripwire)
    - `test -f .planning/experiments/open-questions.md` AND `grep -q 'Decision for Plan' .planning/experiments/open-questions.md` (the empirical decisions from Plan 01 are still present)
  </acceptance_criteria>
  <done>
The experimental CLI System Health agent has been run against 3 canonical questions via the REPL. The skill has been iterated at least once. 2-3 observations are captured in `.planning/experiments/observations.md` with enough detail to inform v1.2 direction. All scope tripwires still pass — no changes to `agents/system_health.py`, no changes to `teams/ibmi_team.py`, no `deep_copy` in the experimental module. The R&D phase is complete enough to know whether the pattern works.
  </done>
</task>

</tasks>

<threat_model>

## Trust Boundaries

| Boundary | Description |
|----------|-------------|
| LLM-generated SQL → `IBMiCLITools.run_sql` | Agent composes SQL text; if f-stringed, injection possible. |
| Skill content → agent context | Skill markdown is loaded into the prompt via `LocalSkills`. A malicious or buggy skill can steer the agent into calling tools wrong. |
| Experimental agent → shared learning namespace | Shared `Namespace.HEALTH` means the experimental variant's outputs seed the MCP variant's memory (and vice versa). |
| Experimental agent → team routing | If accidentally added to `teams/ibmi_team.py`, team coordinator may route chat traffic to the experimental variant. |

## STRIDE Threat Register

| Threat ID | Category | Component | Disposition | Mitigation Plan |
|-----------|----------|-----------|-------------|-----------------|
| T-04-13 | Tampering | SQL injection via skill patterns | mitigate | Skill SQL text is STATIC (never f-stringed). `run_sql(statement)` takes a single arg. Dynamic inputs go through `--param` at the CLI level. Grep tripwire: `grep -cE "f['\"]SELECT" .agents/skills/health-check-sql/SKILL.md` returns 0. |
| T-04-14 | Tampering | Skill that is tool-dispatch in disguise | mitigate | Skill text must contain ZERO `run_tool(` references and ZERO named MCP tool names. Tripwire: `grep -c 'run_tool(' .agents/skills/health-check-sql/SKILL.md` returns 0; `grep -cE '\bsystem_status\b|\bactive_job_info\b|\bmemory_pools\b' .agents/skills/health-check-sql/SKILL.md` returns 0. |
| T-04-15 | Information Disclosure | Shared learning namespace contamination | accept | Per `ARCHITECTURE.md` §1.6, the experimental variant defaults to `Namespace.HEALTH` (shared with MCP sibling). Risk: experimental output seeds production memory. Mitigation: learning writes are scoped per agent_id inside Agno's learning backend; contamination is bounded by ID, not namespace. Revisit only if the REPL checkpoint (Task 3) observes contamination. |
| T-04-16 | Elevation of Privilege | `deep_copy` trap (shared MCP tool state) | mitigate | The experimental module uses fresh `Agent(...)` construction, never `deep_copy`. Tripwire: `grep -q 'deep_copy' agents/experimental/system_health_cli.py` exits 1. See `.planning/research/ARCHITECTURE.md` §1.5 for rationale. |
| T-04-17 | Spoofing | Team coordinator routes traffic to experimental variant | mitigate | `teams/ibmi_team.py` is explicitly out of `files_modified` for Plan 02. Tripwire: `grep -q 'ibmi-system-health-cli' teams/ibmi_team.py` exits 1; `git diff --name-only HEAD -- teams/ibmi_team.py` returns empty. (AGT-04) |
| T-04-18 | Elevation of Privilege | Experimental agent overriding MCP variant's learning | mitigate | Separate `id` via `system_agent_id(AGENT_ID)` (AGENT_ID differs) — learning writes are scoped per agent id in Agno. Same namespace, different ids, no collision. |
| T-04-19 | Tampering | Existing MCP System Health agent accidentally modified | mitigate | `agents/system_health.py` NOT in `files_modified`. Tripwire: `git diff --name-only HEAD -- agents/system_health.py` returns empty across Plan 02 commits. |
| T-04-20 | Repudiation | AGENT_ID not extractable by AST (module loads silently broken) | mitigate | AGENT_ID is a simple module-level string assignment — verified by explicit AST extraction test in Task 2 Step F. `grep -c '^AGENT_ID' agents/experimental/system_health_cli.py` returns 1 (exactly one top-level assignment). |
| T-04-21 | Denial of Service | `IXORA_ENABLE_EXPERIMENTAL` unset in production → import fails | mitigate | The gate is conditional tuple concatenation. If env var unset, the module is never imported at registry build time. The module IS importable directly (e.g., `python -c "from agents.experimental.system_health_cli import ..."`) — only registry registration is gated. This matches the `IXORA_ENABLE_BUILDER` precedent. |
| T-04-22 | Information Disclosure | Experimental agent in `_IBMI_AGENT_MODULES` auto-injects knowledge deps | mitigate | Registered in `_STANDALONE_AGENT_MODULES` (standalone, no auto-deps), NOT `_IBMI_AGENT_MODULES`. Tripwire: `grep -A5 '_IBMI_AGENT_MODULES' app/registry.py | grep -q 'system_health_cli'` exits 1. |
| T-04-23 | Tampering | Skill iteration in REPL without git log (findings invisible) | mitigate | Task 3 acceptance requires `git log --oneline .agents/skills/health-check-sql/SKILL.md` to have >= 2 commits — forces the developer to commit iterations, making evidence of EXP-01 reviewable. |

</threat_model>

<verification>
**Plan-level automated checks (all must pass before plan is marked complete):**

```bash
# Skill exists and is lean
test -f .agents/skills/health-check-sql/SKILL.md
grep -c '^## Pattern [123]' .agents/skills/health-check-sql/SKILL.md   # == 3
grep -c 'run_tool(' .agents/skills/health-check-sql/SKILL.md           # == 0
grep -c 'QSYS2\.' .agents/skills/health-check-sql/SKILL.md             # >= 3
grep -c '# TR:' .agents/skills/health-check-sql/SKILL.md               # >= 3
wc -l .agents/skills/health-check-sql/SKILL.md                         # 150-500

# Experimental agent module
test -f agents/experimental/__init__.py
test -f agents/experimental/system_health_cli.py
test -f agents/instructions/ibmi-system-health-cli.md
grep -c '^AGENT_ID = "ibmi-system-health-cli"' agents/experimental/system_health_cli.py  # == 1
grep -q 'deep_copy' agents/experimental/system_health_cli.py          # exits 1 (no deep_copy)
grep -q 'from agents.tools.ibmi_cli import IBMiCLITools' agents/experimental/system_health_cli.py

# Registry gate
grep -c 'IXORA_ENABLE_EXPERIMENTAL' app/registry.py                   # == 2 (both tuples)
grep -c 'agents.experimental.system_health_cli' app/registry.py       # >= 2

# cli.py entry
grep -c 'system-health-cli' cli.py                                    # >= 1

# Lint + types
uv run ruff check agents/experimental/ app/registry.py cli.py
uv run mypy agents/experimental/system_health_cli.py app/registry.py cli.py --config-file pyproject.toml

# Module imports + registry resolves
IXORA_ENABLE_EXPERIMENTAL=true uv run python -c "from agents.experimental.system_health_cli import AGENT_ID; assert AGENT_ID == 'ibmi-system-health-cli'"
IXORA_ENABLE_EXPERIMENTAL=true uv run python -c "from app.registry import AGENTS; assert 'ibmi-system-health-cli' in AGENTS"
uv run python cli.py --list | grep -q 'system-health-cli'

# Regression tripwires (scope guards)
git diff --name-only HEAD -- agents/system_health.py    # empty (MCP variant unchanged)
git diff --name-only HEAD -- teams/ibmi_team.py         # empty (team routing unchanged)
grep -q 'ibmi-system-health-cli' teams/ibmi_team.py     # exits 1 (AGT-04)

# Human-verify outputs
test -f .planning/experiments/observations.md
grep -cE '^## Observation [12]' .planning/experiments/observations.md  # >= 2
grep -c 'Skill iteration log' .planning/experiments/observations.md    # >= 1
git log --oneline -- .agents/skills/health-check-sql/SKILL.md | wc -l  # >= 2 (iteration committed)

# Container restart + clean startup
docker compose restart agentos-api
sleep 5
docker compose ps agentos-api --format json | grep -q '"State":"running"'
docker compose logs --tail=100 agentos-api 2>&1 | grep -cE 'ImportError|ModuleNotFoundError.*system_health_cli' | grep -q '^0$'
```
</verification>

<success_criteria>
- [ ] `.agents/skills/health-check-sql/SKILL.md` has exactly 3 SQL patterns, zero `run_tool(` references, zero named MCP tool names, >= 3 `# TR:` annotations, 150-500 lines total
- [ ] `agents/experimental/system_health_cli.py` exists with module-level `AGENT_ID = "ibmi-system-health-cli"` (AST-extractable)
- [ ] Experimental module uses fresh `Agent(...)` — zero `deep_copy` references
- [ ] Experimental module imports `IBMiCLITools` from `agents.tools.ibmi_cli` — no MCP toolsets
- [ ] `agents/instructions/ibmi-system-health-cli.md` exists (30-100 lines, WHO/WHAT/WHEN format)
- [ ] `app/registry.py` has `IXORA_ENABLE_EXPERIMENTAL` gate in BOTH `_STANDALONE_AGENT_MODULES` extension AND `_DEFAULT_AGENT_MODULE_ORDER` extension, mirroring `IXORA_ENABLE_BUILDER` shape
- [ ] `cli.py` AGENTS dict has `system-health-cli` entry
- [ ] `uv run python cli.py --list` shows `system-health-cli`
- [ ] `IXORA_ENABLE_EXPERIMENTAL=true` makes the agent appear in `app.registry.AGENTS`
- [ ] `agents/system_health.py` UNCHANGED per `git diff --name-only HEAD`
- [ ] `teams/ibmi_team.py` UNCHANGED per `git diff --name-only HEAD`
- [ ] Docker compose restart succeeds cleanly with no import errors
- [ ] Developer has run the REPL against 3 canonical System Health questions
- [ ] Developer has iterated the skill at least once (>= 2 git commits on the skill file)
- [ ] `.planning/experiments/observations.md` has >= 2 observations + 1 iteration log entry
- [ ] All 9 requirements (AGT-01..04, SKL-01..03, EXP-01..02) implemented
- [ ] `uv run ruff check` and `uv run mypy` pass on all modified Python files
</success_criteria>

<output>
After completion, create `.planning/phases/04-cli-system-health-rd/04-02-experimental-system-health-agent-SUMMARY.md` following the standard summary template. Include:

- Line counts: `SKILL.md`, `system_health_cli.py`, `ibmi-system-health-cli.md`
- The exact registry gate diff (mirror of `IXORA_ENABLE_BUILDER`)
- The exact cli.py AGENTS entry added
- 2-3 observations from `.planning/experiments/observations.md` (copy verbatim — this is the R&D deliverable)
- The skill iteration log entry (before/after/effect)
- A regression-tripwire audit log: "agents/system_health.py unchanged: YES, teams/ibmi_team.py unchanged: YES, deep_copy absent: YES, AGENT_ID module-level: YES"
- Mapping of AGT-01..04 / SKL-01..03 / EXP-01..02 → task → verification command
- Any open questions for v1.2+
- A one-sentence verdict: "skills + primitives + IBMiShell pattern works / partially works / does not work for System Health" with a one-sentence justification
</output>
