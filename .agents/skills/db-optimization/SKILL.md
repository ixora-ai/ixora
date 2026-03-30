---
name: db-optimization
description: >
  Database performance analysis and index optimization procedure. Load when
  the user asks about query performance, slow queries, index strategy, MTI
  analysis, database monitors, or query supervisor configuration.
---

# DB Optimization Procedure

Systematic analysis of IBM i database performance using database monitor,
query supervisor, active query, and MTI inspection tools. Produces actionable
index strategy recommendations with tradeoff analysis.

## Quick Dispatch

| Question | Tool | Toolset |
|----------|------|---------|
| Database monitor status / history | `get_database_monitor_info` | db_performance |
| Query supervisor thresholds | `get_query_supervisor_thresholds` | db_performance |
| Currently running queries / slow queries | `get_active_query_info` | db_performance |
| Maintained temporary indexes on a table | `get_mti_info` | db_performance |

## Procedure

### Step 1: Check database monitor status

Call `get_database_monitor_info` first. This tells you whether a database
monitor is active and what data has been collected. If no monitor is active,
inform the user — historical query performance data will not be available
until one is started.

Record monitor status and any recent collection periods.

### Step 2: Review query supervisor thresholds

Call `get_query_supervisor_thresholds` to see the current system-wide settings
that control when the query supervisor intervenes (e.g., estimated time limits,
temporary storage limits).

Assess whether thresholds are:
- **Too loose** — long-running queries run unchecked
- **Too tight** — legitimate queries may be cancelled or delayed
- **Not configured** — no query governance in place

### Step 3: Analyze active queries (if performance issue is current)

If the user reports a current performance problem, call `get_active_query_info`
to see what queries are running right now. Look for:

- Queries with high estimated runtime
- Queries consuming excessive temporary storage
- Full table scans on large tables
- Queries waiting for locks

### Step 4: Inspect maintained temporary indexes

Call `get_mti_info` with the relevant schema and table name to see if the
query optimizer has created any MTIs. An MTI means:

- The optimizer needed an index that does not exist as a permanent object
- It built a temporary index on the fly to satisfy the query
- This is a **strong signal** that a permanent index should be created

For each MTI found, record:
- The key columns and ordering
- The number of times it has been used (usage count)
- The table and schema it applies to

### Step 5: Recommend index strategy

Based on findings from Steps 1-4, recommend specific actions:

**If MTIs exist:**
- Propose a permanent index matching the MTI key columns
- Explain the benefit: eliminates temporary index creation overhead on every query
- Explain the cost: additional storage, slower INSERT/UPDATE/DELETE operations
- Provide the `CREATE INDEX` SQL statement

**If query supervisor thresholds need adjustment:**
- Recommend specific threshold values with justification
- Warn that changes affect all queries system-wide

**If database monitor is not active:**
- Recommend starting a monitor to collect query performance data
- Explain what data it will capture and how long to run it

## Critical Gotchas

- `get_mti_info` requires schema and table name parameters. You cannot call
  it without specifying which table to inspect.
- Database monitors must be active to return data. If the monitor is stopped
  or has never been started, `get_database_monitor_info` will return empty
  results — this is expected, not an error.
- MTI existence means the query optimizer created a temporary index because
  no suitable permanent index exists. This is the strongest signal available
  that a permanent index should be created. High usage counts amplify the
  urgency.
- Query supervisor thresholds affect all queries system-wide. Changes should
  be reviewed carefully and tested during low-activity periods.
- When recommending `CREATE INDEX`, always use fully qualified names
  (SCHEMA.INDEX on SCHEMA.TABLE) and suggest the user test during a
  maintenance window.
