---
name: health-check-sql
description: >
  System health assessment via inline SQL patterns (experimental CLI
  variant). Load when the user asks about IBM i system health, CPU load,
  active jobs, top storage consumers, or system values like QMAXACTLVL /
  QPFRADJ. Uses raw SQL against QSYS2 views via the ibmi CLI, not curated
  MCP tools.
---

# Health Check — SQL Patterns (experimental)

This skill provides SQL patterns the agent can run via `run_sql` against
QSYS2 views. It is the SQL-pattern variant of the production
`health-check` skill. When this skill is loaded, prefer `run_sql` with
the patterns below over any curated tool.

## When to use

Load this skill when the user asks about:

- Overall system health / CPU utilization / memory usage
- Top CPU consumers or temp-storage consumers
- A specific system value (QMAXACTLVL, QPFRADJ, QPRCMLTTSK, etc.)

All queries below are read-only and safe against QSYS2 views. Execute
them via `run_sql(statement)`. Do NOT wrap them in `CALL` or invent
parameters the CLI does not expose (`ibmi sql` has no `--param` flag;
dynamic values go through static variant queries, not string
interpolation).

---

## Pattern 1 — System status snapshot (CPU load, memory, ASP, jobs)

**Use when:** User asks "how is the system doing?", "what's the CPU
load?", "system overview", or any starting-point health question.

**Target view:** `QSYS2.SYSTEM_STATUS_INFO` (preferred) or the
`QSYS2.SYSTEM_STATUS()` table function.

```sql
-- # TR: SYSTEM_STATUS_INFO added in 7.3 TR3. Older systems must use
-- the SYSTEM_STATUS() table function form shown in the fallback below.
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

**Fallback (pre-7.3 TR3 or if `SYSTEM_STATUS_INFO` returns zero rows):**

```sql
-- TR: Table function form — older syntax, works on 7.3 and earlier
-- with DETAILED_INFO='ALL' so every metric column is populated.
SELECT * FROM TABLE(
  QSYS2.SYSTEM_STATUS(
    RESET_STATISTICS => 'NO',
    DETAILED_INFO => 'ALL'
  )
);
```

**Severity thresholds (inline — no references/ file):**

| Metric | Normal | Warning | Critical |
|--------|--------|---------|----------|
| ELAPSED_CPU_USED | < 70% | 70-90% | > 90% |
| SYSTEM_ASP_USED | < 80% | 80-90% | > 90% |
| PERCENT_TEMP_ADDRESSES | < 50% | 50-75% | > 75% |

**Reporting:** Lead with the severity rating (Normal / Warning /
Critical), then the supporting metrics. If any row is Warning or
Critical, call Pattern 2 to find the top consumers.

**If this fails:**

- Permission error → the CLI's configured user lacks `*USE` on QSYS2.
  Report the error and suggest running
  `GRTOBJAUT OBJ(QSYS2/SYSTEM_STATUS_INFO) OBJTYPE(*VIEW) USER(<user>)
  AUT(*USE)`.
- Column not found → TR mismatch. Fall back to the table function form.
- Zero rows → run the table function form; `SYSTEM_STATUS_INFO` may not
  be populated on very minimal systems.

---

## Pattern 2 — Top CPU / storage consumers (active jobs)

**Use when:** User asks "who's using the most CPU?", "what's eating
storage?", "top consumers", "which jobs are hot right now?"

**Target view:** `QSYS2.ACTIVE_JOB_INFO` table function.

```sql
-- # TR: ACTIVE_JOB_INFO stable since 7.2. TEMPORARY_STORAGE is in MB.
-- ELAPSED_CPU_PERCENTAGE is cumulative since the last statistics reset;
-- pass RESET_STATISTICS => 'NO' to read what's already accumulated.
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

**Variant — sort by temp storage instead of CPU:**

Use the query above with the `ORDER BY` clause replaced by:

```sql
ORDER BY TEMPORARY_STORAGE DESC
```

Keep every other clause identical. Do not f-string or interpolate the
order key — pick one of the two variants verbatim.

**Severity thresholds (inline):**

- Any single job > 25% ELAPSED_CPU_PERCENTAGE on a production system is
  worth investigating.
- TEMPORARY_STORAGE > 1000 (MB) per job suggests runaway SQL or
  unclosed cursors.
- QUSRWRK and QSYSWRK subsystems are the usual suspects for batch
  hotspots; ignore small consumers in QSYSWRK unless the user asks.

**Reporting:** Show the result as a markdown table with JOB_NAME,
AUTHORIZATION_NAME, the sort metric, and one more column for context.
Call out any row that crosses the threshold above.

**If this fails:**

- Timeout → the table function can take seconds on a busy system.
  Narrow the result with `JOB_NAME_FILTER => 'QZDASOINIT'` or similar,
  or increase `IBMI_CLI_TIMEOUT` in the environment.
- `DETAILED_INFO => 'ALL'` returns many more columns but is slower; use
  `'NONE'` for the top-consumers report.
- Column not found → describe the view first via
  `describe('QSYS2.ACTIVE_JOB_INFO','VIEW')`, then use the returned
  column names.

---

## Pattern 3 — System value lookup (QMAXACTLVL and friends)

**Use when:** User asks "what's QMAXACTLVL set to?", "what's the QPFRADJ
value?", or any specific system value inspection.

**Target view:** `QSYS2.SYSTEM_VALUE_INFO`.

```sql
-- # TR: SYSTEM_VALUE_INFO available since 7.1. CURRENT_NUMERIC_VALUE is
-- populated for numeric system values; CURRENT_CHARACTER_VALUE for
-- others. Literal comparisons are case-sensitive — use uppercase.
SELECT
  SYSTEM_VALUE_NAME,
  CURRENT_NUMERIC_VALUE,
  CURRENT_CHARACTER_VALUE
FROM QSYS2.SYSTEM_VALUE_INFO
WHERE SYSTEM_VALUE_NAME = 'QMAXACTLVL';
```

**Variant — look up a common group of values in one call:**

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

**Interpretation (inline guidance):**

- QMAXACTLVL default is 0 (meaning the pool's MAXACT applies). A
  non-zero system-wide cap is unusual and suggests deliberate tuning.
- QPFRADJ controls dynamic performance adjustment; 2 (automatic at IPL
  + runtime) is typical on modern systems.
- QPRCMLTTSK controls SMT-equivalent; 1 (enabled) is the norm on
  Power 8+.

**Reporting:** Show the value, flag anything non-default, and offer to
look up related values if the user is investigating a broader setting.

**If this fails:**

- Empty result for a valid name → the system value may not exist at
  this OS version. Confirm spelling and the introduction TR.
- Column not found → rare; fall back to `RTVSYSVAL` CL via `run_cl`,
  but `run_cl` requires confirmation and should only be used when the
  SQL variant is truly unavailable.

---

## Tripwires — do NOT do these

1. **Do not call curated tools.** This skill's whole point is to
   demonstrate raw SQL against QSYS2. Never write a curated tool name
   as if it were callable — only `run_sql`, `describe`,
   `validate_sql`, and other IBMiCLITools primitives exist for this
   agent.
2. **Do not f-string SQL.** All patterns above are static text. Dynamic
   values go through static variants (e.g., the temp-storage vs CPU
   ORDER BY swap), not string interpolation. The `ibmi sql` CLI does
   not expose a parameter-binding flag.
3. **Do not skip TR notes.** If you extend this skill with a new
   pattern, add a `# TR:` comment on the first line of the SQL
   explaining which OS version the view/column targets.
4. **Do not add `references/` subdirectories in this phase.** The v1.1
   scope is "lean skill, 150-300 lines, inline everything." If this
   skill grows past 500 lines, split later.
5. **Do not drift into severity/collection topics beyond these three
   patterns.** Memory pools, collection services, joblog analysis, and
   HTTP server metrics are out of scope for the experimental variant
   in v1.1. If the user asks, redirect to the MCP-based System Health
   Agent.
