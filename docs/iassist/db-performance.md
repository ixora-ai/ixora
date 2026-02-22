# Database Performance Agent — iAssist SQL Services

## Overview

- **Agent ID:** `ibmi-db-performance`
- **Name:** IBM i Database Performance
- **Domain:** db-performance
- **Learning Namespace:** `db_perf`
- **Toolset:** `db_performance`
- **Service Categories:** `DATABASE-PERFORMANCE` + `DATABASE-PLAN CACHE` (from `QSYS2.SERVICES_INFO`)

## Architecture: Curated + Discovery

The db-performance agent follows the iAssist factory pattern:

1. **4 curated YAML tools** — highest-value, pre-optimized read-only operations from DATABASE-PERFORMANCE
2. **Service discovery tool** — queries `QSYS2.SERVICES_INFO` for both categories
3. **Dynamic SQL capability** — `execute_sql` / `validate_query` / `describe_sql_object` pipeline
4. **Instructions with precedence**: curated tools > discovery > custom SQL

## Service Catalog

### DATABASE-PERFORMANCE (10 services)

Query to discover all services:

```sql
SELECT SERVICE_NAME, SERVICE_SCHEMA_NAME, SQL_OBJECT_TYPE, EXAMPLE
  FROM QSYS2.SERVICES_INFO
  WHERE SERVICE_CATEGORY = 'DATABASE-PERFORMANCE'
  ORDER BY SQL_OBJECT_TYPE, SERVICE_NAME
```

#### Curated Tools (4)

| # | Tool Name | Source Service | SQL Type | Purpose |
|---|-----------|---------------|----------|---------|
| 1 | `get_database_monitor_info` | `QSYS2.DATABASE_MONITOR_INFO` | VIEW | List database monitors and their status |
| 2 | `get_query_supervisor_thresholds` | `QSYS2.QUERY_SUPERVISOR` | VIEW | Show Query Supervisor threshold rules |
| 3 | `get_active_query_info` | `QSYS2.ACTIVE_QUERY_INFO` | TABLE FUNCTION | Inspect active queries and MTI usage |
| 4 | `get_mti_info` | `QSYS2.MTI_INFO` | TABLE FUNCTION | Analyze MTIs over a specific table |

#### Not Curated (write procedures — available via discovery + dynamic SQL)

- `SYSTOOLS.ACT_ON_INDEX_ADVICE` — Create permanent indexes from MTI advice (WRITE)
- `SYSTOOLS.HARVEST_INDEX_ADVICE` — Harvest index creation statements (WRITE)
- `SYSTOOLS.REMOVE_INDEXES` — Remove unused indexes (DESTRUCTIVE)
- `QSYS2.ADD_QUERY_THRESHOLD` — Add a Query Supervisor threshold (WRITE)
- `QSYS2.REMOVE_QUERY_THRESHOLD` — Remove a Query Supervisor threshold (WRITE)
- `QSYS2.RESET_TABLE_INDEX_STATISTICS` — Reset index statistics (WRITE)

### DATABASE-PLAN CACHE (14 services)

All services in this category are PROCEDUREs (write/management operations). None are curated.
Discoverable via `list_sql_services('DATABASE-PLAN CACHE')`.

```sql
SELECT SERVICE_NAME, SERVICE_SCHEMA_NAME, SQL_OBJECT_TYPE, EXAMPLE
  FROM QSYS2.SERVICES_INFO
  WHERE SERVICE_CATEGORY = 'DATABASE-PLAN CACHE'
  ORDER BY SQL_OBJECT_TYPE, SERVICE_NAME
```

- `QSYS2.CHANGE_PLAN_CACHE_SIZE` — Resize the plan cache
- `QSYS2.CLEAR_PLAN_CACHE` — Clear the entire plan cache
- `QSYS2.DUMP_PLAN_CACHE` — Capture a complete plan cache snapshot
- `QSYS2.DUMP_PLAN_CACHE_TOPN` — Capture top N heaviest queries
- `QSYS2.DUMP_PLAN_CACHE_PROPERTIES` — Retrieve plan cache properties
- `QSYS2.DUMP_SNAP_SHOT_PROPERTIES` — Retrieve snapshot properties
- `QSYS2.START_PLAN_CACHE_EVENT_MONITOR` — Start an event monitor
- `QSYS2.END_PLAN_CACHE_EVENT_MONITOR` — End a specific event monitor
- `QSYS2.END_ALL_PLAN_CACHE_EVENT_MONITORS` — End all event monitors
- `QSYS2.IMPORT_PC_EVENT_MONITOR` — Import an event monitor
- `QSYS2.IMPORT_PC_SNAPSHOT` — Import a snapshot
- `QSYS2.REMOVE_PC_EVENT_MONITOR` — Remove an event monitor
- `QSYS2.REMOVE_PC_SNAPSHOT` — Remove a snapshot
- `QSYS2.REMOVE_PERFORMANCE_MONITOR` — Remove a performance monitor

## Tool Precedence

1. **Curated tools** — pre-optimized, guardrailed, always prefer these
2. **Service discovery** — `list_sql_services('DATABASE-PERFORMANCE')` or `list_sql_services('DATABASE-PLAN CACHE')`
3. **Dynamic SQL** — `validate_query` > `execute_sql` as last resort
4. **Write operations** — generate SQL and present to user for confirmation

## Workflow

```
1. Check database monitors
   get_database_monitor_info → inspect output with dynamic SQL

2. Review query guardrails
   get_query_supervisor_thresholds

3. Analyze active queries
   get_active_query_info (filter by job or system-wide)

4. Inspect MTIs
   get_mti_info (per-table analysis) → recommend permanent indexes

5. Plan cache operations
   list_sql_services('DATABASE-PLAN CACHE') → present CALL for confirmation
```

## Files

| File | Purpose |
|------|---------|
| `tools/db-performance.yaml` | 4 curated tool definitions |
| `tools/service-discovery.yaml` | Shared discovery tool |
| `agents/db_performance_agent.py` | Agent + team member |
| `tests/test_db_performance_tools.py` | Tool-specific tests |
| `docs/iassist/db-performance.md` | This documentation |

## Usage Examples

```bash
# CLI one-shot
uv run python cli.py --agent db-performance --prompt "Show me the active database monitors"

# Interactive REPL
uv run python cli.py --agent db-performance

# MTI analysis
uv run python cli.py --agent db-performance --prompt "What MTIs exist over the TOYSTORE/SALES table?"

# Discovery test
uv run python cli.py --agent db-performance --prompt "What plan cache services are available?"
```

## Factory Repeatability

This agent was built using the iAssist factory pattern. To create the next category agent:

1. Query `SERVICES_INFO WHERE SERVICE_CATEGORY = '{NEXT}'`
2. Curate 5-10 highest-value services > `tools/<slug>.yaml`
3. `uv run python parse_mcp_tools.py`
4. Create `agents/<slug>_agent.py` with curated + `service_discovery` + SQL_TOOLS
5. Register in `app/main.py` + `cli.py`
6. Add tests + docs using the template
