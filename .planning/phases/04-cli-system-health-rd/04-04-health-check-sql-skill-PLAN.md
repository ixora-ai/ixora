---
phase: 04-cli-system-health-rd
plan: 04
type: execute
wave: 2
depends_on: [01]
files_modified:
  - .agents/skills/health-check-sql/SKILL.md
autonomous: true
requirements: [SKL-01, SKL-02, SKL-03]
tags: [r-and-d, ibmi, skills, agent-skills-spec]
must_haves:
  truths:
    - ".agents/skills/health-check-sql/SKILL.md exists and conforms to the Anthropic Agent Skills spec (YAML frontmatter + body)"
    - "Skill contains 3-5 SQL patterns covering System Health investigations: system status, top CPU, storage, memory pressure, system values"
    - "Every SQL block is inline text the agent can read directly — no references to MCP tool names (run_tool, system_status, memory_pools, etc.)"
    - "Every SQL block has a TR annotation where TR level matters (informal comment, not full audit)"
    - "Every SQL pattern has an 'If this fails, try X' recovery note"
    - "Skill file is under 500 lines total (Agent Skills spec ceiling)"
    - "Skill passes the tool-dispatch-in-disguise check: zero run_tool( references, zero named MCP tool references"
  artifacts:
    - path: ".agents/skills/health-check-sql/SKILL.md"
      provides: "Procedural SQL knowledge for System Health investigations"
      contains: "QSYS2.SYSTEM_STATUS"
      min_lines: 150
  key_links:
    - from: ".agents/skills/health-check-sql/SKILL.md"
      to: "QSYS2.SYSTEM_STATUS"
      via: "inline SQL pattern"
      pattern: "SELECT.*QSYS2\\.SYSTEM_STATUS"
    - from: ".agents/skills/health-check-sql/SKILL.md"
      to: "IBMiCLITools (Plan 02 run_sql)"
      via: "agent composes the SQL text into a run_sql call at runtime"
      pattern: "run_sql"
---

<objective>
Author `.agents/skills/health-check-sql/SKILL.md` — a new skill that encodes System Health procedural knowledge as **SQL patterns** rather than tool-name dispatch. The experimental CLI-based agent (Plan 05) loads this skill via Agno's `LocalSkills`, and at runtime the agent reads the SQL text and passes it to `IBMiCLITools.run_sql(...)` directly. No MCP tool names, no `run_tool(...)` references, no tool-dispatch-in-disguise.

This skill is the **contrast variable** that makes Phase 4 a real R&D experiment: the existing `health-check` skill (untouched) dispatches by tool name; this new `health-check-sql` skill provides inline SQL. Plan 06's REPL exploration compares the agent's behavior under each.

Purpose: Give the experimental agent procedural SQL knowledge structured as skill content, not tool dispatch.
Output: `.agents/skills/health-check-sql/SKILL.md` — 150-480 lines, 3-5 SQL patterns, TR-annotated, recovery clauses, no MCP tool references.

Requirements:
- **SKL-01**: Skill exists with SQL patterns for 3-5 key investigations
- **SKL-02**: Zero `run_tool(` references; zero named MCP tool references
- **SKL-03**: TR annotations where TR level matters (informal)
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
@.planning/research/PITFALLS.md
@./CLAUDE.md
@.agents/skills/health-check/SKILL.md
@tools/performance.yaml
@tools/daily-health.yaml

<interfaces>
<!-- Existing health-check/SKILL.md (116 lines) — the contrast variable -->
<!-- This skill uses TOOL NAMES (system_status, memory_pools, active_job_info, ...) -->
<!-- as dispatch keys. It is the baseline. The NEW skill uses SQL PATTERNS instead. -->

Read `.agents/skills/health-check/SKILL.md` directly — do NOT reproduce its
frontmatter here. Summary of what it contains:
- YAML frontmatter with `name: health-check` and a `description:` block
- A "Quick Dispatch" markdown table mapping questions to TOOL NAMES
  (`system_status`, `memory_pools`, `active_job_info`, `system_activity`, ...)
- Step-by-step tool-call sequence: call `system_status`, then `memory_pools`
  if memory looks tight, then `active_job_info` for top consumers
- Severity thresholds for CPU / ASP / temp storage / memory / job counts

This plan's new skill (`health-check-sql`) MUST contain zero tool-name
dispatch. SQL text inline instead. Load the actual file before authoring to
see the exact shape to deliberately NOT replicate.

Read `tools/performance.yaml` and `tools/daily-health.yaml` directly for
canonical SQL — each entry has a `description:` (procedural prose, becomes
skill narrative) and a `statement:` (SQL, becomes a fenced code block).
Target tools to extract SQL from (do NOT reference them by name in the skill):
system_status, active_job_info, memory_pools, temp_storage_buckets,
system_values, joblog_info, system_value_lookup.

Agno LocalSkills supported frontmatter fields: `name` (required),
`description` (required), `license`, `compatibility`, `metadata`,
`allowed-tools`. The new skill should use only `name` and `description`.
</interfaces>
</context>

<tasks>

<task type="auto" tdd="false">
  <name>Task 1: Author SKILL.md with 5 SQL patterns, TR annotations, recovery clauses</name>
  <files>.agents/skills/health-check-sql/SKILL.md</files>
  <read_first>
    - .agents/skills/health-check/SKILL.md (contrast variable — understand the tool-dispatch pattern we're deliberately NOT replicating)
    - tools/performance.yaml (read the `description` and `statement` for: system_status, active_job_info, memory_pools, temp_storage_buckets, system_values)
    - tools/daily-health.yaml (read system_value_lookup and joblog_info for parameterized patterns)
    - .planning/research/PITFALLS.md (search for "TR" and "RESET_STATISTICS" — critical gotchas that must appear in the skill)
  </read_first>
  <action>
    Create `.agents/skills/health-check-sql/SKILL.md`. This is a single-file skill — no `references/` directory this phase (explicitly deferred per CONTEXT.md line 80).

    **File structure (Anthropic Agent Skills open spec):**

    The file begins with YAML frontmatter (three dashes, YAML body, three dashes) using ONLY the `name` and `description` fields. Set `name: health-check-sql`. Write a ~40-60 word `description:` explaining when to load (overall health, CPU, memory pressure, disk/ASP, top-consuming jobs, system value lookup) and what the skill provides (inline SQL for QSYS2 performance services with TR-level notes and recovery guidance).

    After the frontmatter, write the skill body:

    **Body structure:**

    1. **H1 title:** `# Health Check via Raw SQL`

    2. **Intro paragraph:** Procedural knowledge for investigating IBM i system health using inline SQL against QSYS2 performance services. Pairs with `IBMiCLITools.run_sql` primitives — the agent composes the SQL text from this skill and passes it directly to the shell. No curated tool wrappers.

    3. **H2 "When to load":** Same guidance as the frontmatter description but longer. Explicitly list what NOT to load for (security audit, DB schema exploration, PTF management, work management — those have other agents).

    4. **H2 "Investigation flow":** Work top-down — start with the overall snapshot (Pattern 1), then drill into whichever dimension looks elevated. Always call `describe` against a QSYS2 view before trusting its columns; TR level mismatches silently return NULL rather than erroring.

    5. **Five `## Pattern N —` sections** (H2 headings), one per canonical investigation:

    **Pattern 1 — Overall system snapshot**
    - Use when: user asks "how is the system doing?" or wants a morning health check
    - SQL block (fenced `sql`): `SELECT * FROM TABLE(QSYS2.SYSTEM_STATUS(RESET_STATISTICS => 'YES', DETAILED_INFO => 'ALL')) AS X`
    - What it returns: CPU (total/interactive/batch/DB), main storage, ASP, job count, temp storage
    - **TR note:** `DETAILED_INFO=>'ALL'` is available on IBM i 7.4 TR3+ and 7.5 base. On older TRs, omit the argument. If the call errors with SQL0104, drop `DETAILED_INFO` and retry.
    - **Gotcha:** `RESET_STATISTICS=>'YES'` means counters are a fresh snapshot from query moment, NOT cumulative since IPL. Two consecutive calls report different CPU percentages even on an idle system.
    - **Severity thresholds:** CPU >90% sustained = Critical, 70-90% = Warning, <70% = Normal. ASP >90% = Critical, 75-90% = Warning, <75% = Normal.
    - **If this fails:** Try `describe QSYS2.SYSTEM_STATUS` to inspect available columns. If the table function itself is missing, the system is below TR minimum for Phase 4 and this skill does not apply.

    **Pattern 2 — Top CPU-consuming active jobs**
    - Use when: after Pattern 1 shows elevated CPU, or user asks about top jobs / running hot
    - SQL block (fenced `sql`) selecting `JOB_NAME, SUBSYSTEM, JOB_USER, FUNCTION, FUNCTION_TYPE, ELAPSED_CPU_PERCENTAGE, ELAPSED_TOTAL_DISK_IO_COUNT, TEMPORARY_STORAGE` from `TABLE(QSYS2.ACTIVE_JOB_INFO(SUBSYSTEM_LIST_FILTER => 'QUSRWRK,QSYSWRK', RESET_STATISTICS => 'YES', DETAILED_INFO => 'ALL')) AS J ORDER BY ELAPSED_CPU_PERCENTAGE DESC FETCH FIRST 10 ROWS ONLY`
    - **TR note:** `ELAPSED_CPU_PERCENTAGE` is available on 7.4 TR6+ and 7.5 base. On older TRs, the column returns NULL silently — agent MUST check first row for non-NULL before trusting the sort.
    - **Gotcha:** `SUBSYSTEM_LIST_FILTER` defaults to QUSRWRK+QSYSWRK. Workloads in QBATCH or custom subsystems will NOT appear unless the filter is widened.
    - **If this fails:** Drop `DETAILED_INFO` first (some TRs error on it), then drop the ORDER BY and filter client-side in the agent.

    **Pattern 3 — Storage / ASP consumers**
    - Use when: Pattern 1 shows ASP elevated, or user asks about disk usage / top storage
    - SQL block 1 (ASP-level, fenced `sql`): `SELECT ASP_NUMBER, TOTAL_CAPACITY, TOTAL_CAPACITY_AVAILABLE, DECIMAL((1.0 - DOUBLE(TOTAL_CAPACITY_AVAILABLE) / NULLIF(DOUBLE(TOTAL_CAPACITY), 0)) * 100, 5, 2) AS PERCENT_USED FROM QSYS2.ASP_INFO ORDER BY ASP_NUMBER`
    - SQL block 2 (user profile consumers, fenced `sql`): `SELECT AUTHORIZATION_NAME, STORAGE_USED, MAXIMUM_STORAGE_ALLOWED FROM QSYS2.USER_STORAGE WHERE STORAGE_USED IS NOT NULL ORDER BY STORAGE_USED DESC FETCH FIRST 10 ROWS ONLY`
    - **TR note:** `QSYS2.ASP_INFO` stable since 7.3. `QSYS2.USER_STORAGE` column `MAXIMUM_STORAGE_ALLOWED` was added in 7.4 TR2 — returns NULL on older TRs.
    - **Gotcha:** `QSYS2.SYSDISKSTAT` is frequently suggested by models for disk drill-down. Its column set varies significantly across TRs — 7.4 TR10 / 7.5 TR4 / 7.6 base each added columns returning NULL on older PTF groups. Use `describe QSYS2.SYSDISKSTAT` before writing SQL against it; prefer `QSYS2.ASP_INFO` for ASP-level summaries.
    - **If this fails:** Narrow the column list to `ASP_NUMBER, TOTAL_CAPACITY, TOTAL_CAPACITY_AVAILABLE` — core columns stable since 7.3.

    **Pattern 4 — Memory pool pressure**
    - Use when: Pattern 1 shows main storage elevated, or user asks about memory / page faulting / pool sizing
    - SQL block (fenced `sql`): `SELECT POOL_NAME, POOL_ID, SUBSYSTEM_NAME, CURRENT_SIZE, DEFINED_SIZE, RESERVED_SIZE, CURRENT_THREADS, MAXIMUM_ACTIVE_THREADS, DATABASE_FAULTS, NON_DATABASE_FAULTS FROM QSYS2.MEMORY_POOL_INFO ORDER BY DATABASE_FAULTS + NON_DATABASE_FAULTS DESC`
    - **What to look for:** high DATABASE_FAULTS + NON_DATABASE_FAULTS in *BASE pool = page thrashing; CURRENT_THREADS approaching MAXIMUM_ACTIVE_THREADS = pool saturated; CURRENT_SIZE well below DEFINED_SIZE = performance adjuster shrank the pool
    - **TR note:** `QSYS2.MEMORY_POOL_INFO` column set stable across 7.3+. Faulting-rate snapshots reflect query moment — interpret single high readings cautiously.
    - **If this fails:** Fallback is `QSYS2.MEMORY_POOL` (no `_INFO` suffix) — older compat view returning the same core columns on 7.3.

    **Pattern 5 — System value lookup**
    - Use when: user asks for QMAXACTLVL, QPFRADJ, QDYNPTYSCD, or any system value affecting performance
    - SQL block 1 (single value, fenced `sql`): `SELECT SYSTEM_VALUE_NAME, CURRENT_NUMERIC_VALUE, CURRENT_CHARACTER_VALUE FROM QSYS2.SYSTEM_VALUE_INFO WHERE SYSTEM_VALUE_NAME = 'QMAXACTLVL'`
    - SQL block 2 (performance-relevant group, fenced `sql`): same columns with `WHERE SYSTEM_VALUE_NAME IN ('QMAXACTLVL', 'QPFRADJ', 'QDYNPTYSCD', 'QPRCMLTTSK', 'QAUTOCFG', 'QCCSID')`
    - **TR note:** `QSYS2.SYSTEM_VALUE_INFO` stable across 7.3+.
    - **Gotcha:** Some system values are character type, some numeric — use `COALESCE(VARCHAR(CURRENT_NUMERIC_VALUE), CURRENT_CHARACTER_VALUE)` when presenting results.
    - **If this fails:** Fall back to CL command via `run_cl("DSPSYSVAL QMAXACTLVL")` — always works, slower, less structured output.

    6. **H2 "Interpretation guidance":** Numbered list (5 items) explaining how to rate findings (Normal/Warning/Critical), present a one-line summary with highest severity, show metrics in a compact table, suggest follow-up only for Warning+Critical, and call out TR-level uncertainty if any column returned NULL.

    7. **H2 "Critical gotchas (cross-pattern)":** Bullet list containing the four tripwires:
       - RESET_STATISTICS=>'YES' means fresh snapshot, not historical. Don't compare two runs as a trend.
       - QSYS2 views return NULL for TR-gated columns. NULL is NOT zero — flag as "unknown, possibly TR mismatch".
       - ACTIVE_JOB_INFO filters to QUSRWRK+QSYSWRK by default. Custom subsystems invisible unless widened.
       - Large result sets from ACTIVE_JOB_INFO or MEMORY_POOL_INFO can exceed subprocess stdout buffer — use FETCH FIRST N ROWS ONLY.

    **Constraints:**
    - Target length: 200-350 lines. Hard ceiling: 500 lines.
    - Frontmatter fields: `name` + `description` only. No `allowed-tools`, no `metadata`, no `license`. Keep minimal for R&D phase.
    - **ZERO** `run_tool(` references anywhere in the file (grep-verified).
    - **ZERO** named MCP tool references — no mentions of `system_status`, `memory_pools`, `active_job_info`, `temp_storage_buckets`, `system_values`, `joblog_info`, `system_value_lookup`, `http_server`, `remote_connections`, `collection_services`, `collection_categories`, `system_activity`, `unnamed_temp_storage`. These are the 13 tools Plan 05's agent deliberately does NOT use. Grep checks enforce this.
    - Every SQL block must have at least one TR note (SKL-03). Phrases like "TR note:" or "TR-level" or "available on 7.X TR" all count.
    - Every pattern must have an "If this fails" recovery clause.
    - Use fenced code blocks with the `sql` language identifier.
    - Markdown — not YAML-only, not Python.

    **After writing:** Run a self-verification with these checks:
    - `wc -l .agents/skills/health-check-sql/SKILL.md` returns 200-500
    - `grep -c '```sql' .agents/skills/health-check-sql/SKILL.md` returns 5 or more
    - `grep -ciE '(TR note|TR-level|TR[0-9])' .agents/skills/health-check-sql/SKILL.md` returns 5 or more
    - `grep -ciE 'if this fails' .agents/skills/health-check-sql/SKILL.md` returns 5 or more
    - `grep -c 'run_tool(' .agents/skills/health-check-sql/SKILL.md` returns 0

    No Python code involved; no ruff/mypy needed. No docker restart needed (skills files are read at agent construction, and the agent doesn't exist yet — Plan 05 creates it).
  </action>
  <verify>
    <automated>test -f .agents/skills/health-check-sql/SKILL.md && [ $(wc -l < .agents/skills/health-check-sql/SKILL.md) -ge 150 ] && [ $(wc -l < .agents/skills/health-check-sql/SKILL.md) -le 500 ] && grep -q '^name: health-check-sql' .agents/skills/health-check-sql/SKILL.md && grep -q '^description:' .agents/skills/health-check-sql/SKILL.md && [ $(grep -c '```sql' .agents/skills/health-check-sql/SKILL.md) -ge 5 ] && ! grep -q 'run_tool(' .agents/skills/health-check-sql/SKILL.md</automated>
  </verify>
  <acceptance_criteria>
    - `test -f .agents/skills/health-check-sql/SKILL.md` exits 0
    - `wc -l < .agents/skills/health-check-sql/SKILL.md` returns a number 150 or more AND 500 or less (length budget)
    - `grep -c '^name: health-check-sql$' .agents/skills/health-check-sql/SKILL.md` returns 1 (frontmatter `name` present)
    - `grep -c '^description:' .agents/skills/health-check-sql/SKILL.md` returns 1 (frontmatter `description` present)
    - `grep -c '^## Pattern ' .agents/skills/health-check-sql/SKILL.md` returns 3 or more AND 7 or less (3-5 patterns target per SKL-01; accept up to 7 for headroom)
    - `grep -c '```sql' .agents/skills/health-check-sql/SKILL.md` returns 5 or more (fenced SQL blocks — 5 patterns + possible alternates)
    - `grep -c 'QSYS2\.SYSTEM_STATUS' .agents/skills/health-check-sql/SKILL.md` returns 1 or more (Pattern 1 present)
    - `grep -c 'QSYS2\.ACTIVE_JOB_INFO' .agents/skills/health-check-sql/SKILL.md` returns 1 or more (Pattern 2 present)
    - `grep -ciE 'QSYS2\.(ASP_INFO|USER_STORAGE|SYSDISKSTAT)' .agents/skills/health-check-sql/SKILL.md` returns 1 or more (Pattern 3 present)
    - `grep -c 'QSYS2\.MEMORY_POOL' .agents/skills/health-check-sql/SKILL.md` returns 1 or more (Pattern 4 present)
    - `grep -c 'QSYS2\.SYSTEM_VALUE_INFO' .agents/skills/health-check-sql/SKILL.md` returns 1 or more (Pattern 5 present)
    - `grep -ciE '(TR note|TR-level|7\\.[456]|TR[0-9])' .agents/skills/health-check-sql/SKILL.md` returns 5 or more (SKL-03 — TR annotations on every pattern)
    - `grep -ci 'if this fails' .agents/skills/health-check-sql/SKILL.md` returns 5 or more (recovery clause per pattern)
    - **Tool-dispatch-in-disguise check (SKL-02):**
      - `grep -c 'run_tool(' .agents/skills/health-check-sql/SKILL.md` returns 0
      - `grep -cE '\\bsystem_status\\b|\\bmemory_pools\\b|\\bactive_job_info\\b|\\btemp_storage_buckets\\b|\\bsystem_values\\b|\\bjoblog_info\\b|\\bsystem_value_lookup\\b|\\bhttp_server\\b|\\bremote_connections\\b|\\bcollection_services\\b|\\bcollection_categories\\b|\\bsystem_activity\\b|\\bunnamed_temp_storage\\b' .agents/skills/health-check-sql/SKILL.md` returns 0 (zero named MCP tool references)
    - `grep -ciE 'RESET_STATISTICS' .agents/skills/health-check-sql/SKILL.md` returns 1 or more (critical gotcha from PITFALLS.md documented)
    - `grep -ciE '(NULL|null)' .agents/skills/health-check-sql/SKILL.md` returns 1 or more (TR-mismatch NULL warning addressed)
  </acceptance_criteria>
  <done>
    SKILL.md created at `.agents/skills/health-check-sql/SKILL.md` with valid Agent Skills frontmatter, 3-5 SQL patterns (Pattern 1-5 or 1-7), TR annotations on every pattern, recovery clauses on every pattern, RESET_STATISTICS gotcha documented, zero MCP tool references, length within 150-500 lines. All 3 SKL requirements satisfied.
  </done>
</task>

</tasks>

<threat_model>
## Trust Boundaries

| Boundary | Description |
|----------|-------------|
| Skill file <-> agent runtime | Skill content loaded into agent context; must not contain tool-name dispatch that would reintroduce the curated-tool coupling this phase is trying to avoid |
| SQL text <-> `run_sql` subprocess | SQL patterns in the skill are STATIC; the agent composes parameters. Skill MUST NOT suggest f-string SQL construction |

## STRIDE Threat Register

| Threat ID | Category | Component | Disposition | Mitigation Plan |
|-----------|----------|-----------|-------------|-----------------|
| T-04-04-01 | Tampering | Skill reintroduces tool-name dispatch (tool-dispatch-in-disguise) | mitigate | Grep check: `grep -c 'run_tool(' SKILL.md` returns 0; grep check of 13 curated tool names returns 0. PITFALLS.md Pitfall 8. |
| T-04-04-02 | Tampering | Skill suggests f-string SQL construction as a pattern | mitigate | Skill SQL blocks are static text only. No `f'SELECT ... {user_input}'` patterns anywhere. Acceptance criteria include grep against `f['\"]SELECT`. |
| T-04-04-03 | Information Disclosure | Skill leaks credentials or hostnames into version control | mitigate | Skill contains NO host/user/password strings. Acceptance criteria grep for common credential patterns. |
| T-04-04-04 | Denial of Service | Skill SQL patterns suggest unbounded SELECT producing huge output | mitigate | Every pattern with potential for large results includes `FETCH FIRST N ROWS ONLY`. Documented in "Critical gotchas (cross-pattern)" section. |
| T-04-04-05 | Information Disclosure | Skill SQL suggests querying security-sensitive views (QSYS2.USER_INFO, SECURITY views) | accept | This skill is scoped to System Health; no security views in scope. Phase 4 does not address security agent. |
| T-04-04-06 | Repudiation | TR-level mismatch silently returns wrong data | mitigate | Every pattern has a TR note (SKL-03); "Critical gotchas" section explicitly warns NULL != zero; agent instructed to flag NULL as unknown. |
</threat_model>

<verification>
- Skill file exists at canonical path
- Frontmatter parses (manually inspect: `name:` + `description:` visible in first 10 lines)
- 3-5 `## Pattern ` sections present
- 5+ `` ```sql `` fenced blocks present
- Every pattern has TR note + recovery clause
- Zero tool-dispatch (run_tool, named MCP tools)
- Length 150-500 lines
- Critical gotchas section explains RESET_STATISTICS + NULL semantics
</verification>

<success_criteria>
1. SKL-01: `.agents/skills/health-check-sql/SKILL.md` exists with 3-5 SQL patterns covering: overall status, top CPU, storage, memory, system values
2. SKL-02: Zero `run_tool(` references; zero named MCP tool references (13-tool grep check passes)
3. SKL-03: Every SQL pattern has a TR annotation (informal comment or callout)
4. Every pattern has an "If this fails" recovery clause
5. Critical tripwires documented: RESET_STATISTICS snapshot semantics, NULL-as-TR-mismatch, ACTIVE_JOB_INFO default subsystem filter
6. File length within 150-500 lines (Agent Skills spec ceiling respected)
7. Valid Anthropic Agent Skills frontmatter (`name`, `description`)
</success_criteria>

<output>
After completion, create `.planning/phases/04-cli-system-health-rd/04-04-health-check-sql-skill-SUMMARY.md` documenting:
- Number of patterns authored (3-5)
- Final line count
- Any patterns that diverged from the plan's canonical 5 (e.g. merged or split)
- Grep-verifiable tripwire checks that passed
- Git commit touching `.agents/skills/health-check-sql/SKILL.md`
</output>
