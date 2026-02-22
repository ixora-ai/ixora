# Performance Monitor Agent — iAssist SQL Services

## Overview

- **Agent ID:** `ibmi-performance-monitor`
- **Name:** IBM i Performance Monitor
- **Domain:** Performance Monitoring
- **Learning Namespace:** `perf`
- **Toolsets:** `performance` + `service_discovery`
- **Service Category:** `PERFORMANCE` (from `QSYS2.SERVICES_INFO`)

## Architecture: Curated + Discovery

The performance agent follows the iAssist factory pattern:

1. **11 curated YAML tools** — highest-value, pre-optimized read-only operations drawn from multiple service categories
2. **Service discovery tool** — queries `QSYS2.SERVICES_INFO` for the PERFORMANCE category
3. **Dynamic SQL capability** — `execute_sql` / `validate_query` / `describe_sql_object` pipeline
4. **Instructions with precedence**: curated tools → discovery → custom SQL

## Service Catalog

The PERFORMANCE category contains only 1 service (COLLECTION_SERVICES_INFO), but the agent draws tools from multiple categories to provide a comprehensive performance monitoring view.

```sql
SELECT SERVICE_NAME, SERVICE_SCHEMA_NAME, SQL_OBJECT_TYPE, EXAMPLE
  FROM QSYS2.SERVICES_INFO
  WHERE SERVICE_CATEGORY = 'PERFORMANCE'
  ORDER BY SQL_OBJECT_TYPE, SERVICE_NAME
```

### Curated Tools (11)

| # | Tool Name | Source Service | SQL Type | Purpose |
|---|-----------|---------------|----------|---------|
| 1 | `system_status` | `QSYS2.SYSTEM_STATUS` | TABLE FUNCTION | Overall system performance stats |
| 2 | `system_activity` | `QSYS2.SYSTEM_ACTIVITY_INFO` | TABLE FUNCTION | Current system activity |
| 3 | `remote_connections` | `QSYS2.NETSTAT_INFO` | VIEW | Count of remote connections |
| 4 | `memory_pools` | `QSYS2.MEMORY_POOL` | TABLE FUNCTION | Memory pool sizes and utilization |
| 5 | `temp_storage_buckets` | `QSYS2.SYSTMPSTG` | VIEW | Named temporary storage usage |
| 6 | `unnamed_temp_storage` | `QSYS2.SYSTMPSTG` | VIEW | Unnamed temporary storage total |
| 7 | `http_server` | `QSYS2.HTTP_SERVER_INFO` | VIEW | HTTP server performance metrics |
| 8 | `system_values` | `QSYS2.SYSTEM_VALUE_INFO` | VIEW | Current numeric system values |
| 9 | `collection_services` | `QSYS2.COLLECTION_SERVICES_INFO` | VIEW | Collection Services config |
| 10 | `collection_categories` | `QSYS2.COLLECTION_SERVICES_INFO` | VIEW | Category settings and intervals |
| 11 | `active_job_info` | `QSYS2.ACTIVE_JOB_INFO` | TABLE FUNCTION | Top CPU consumers |

### Not Curated (available via discovery + dynamic SQL)

- The PERFORMANCE category has only 1 service (COLLECTION_SERVICES_INFO), which is already curated.
- The agent draws tools from WORK MANAGEMENT, COMMUNICATION, and SYSTEM HEALTH categories for a comprehensive performance view. Additional services in those categories remain available via discovery and dynamic SQL.

## Tool Precedence

1. **Curated tools** — pre-optimized, guardrailed, always prefer these
2. **Service discovery** — `list_sql_services('PERFORMANCE')` for additional services
3. **Dynamic SQL** — `validate_query` → `execute_sql` as last resort
4. **Write operations** — generate SQL and present to user for confirmation

## Workflow

```
1. System overview
   system_status → system_activity

2. Memory analysis
   memory_pools → temp_storage_buckets → unnamed_temp_storage

3. Network and services
   remote_connections → http_server

4. Configuration review
   system_values → collection_services → collection_categories

5. CPU analysis
   active_job_info (top consumers)

6. Advanced investigation
   list_sql_services('PERFORMANCE') → validate_query → execute_sql
```

## Files

| File | Purpose |
|------|---------|
| `tools/performance.yaml` | 11 curated tool definitions |
| `tools/service-discovery.yaml` | Shared discovery tool |
| `agents/performance_agent.py` | Agent + team member |
| `docs/iassist/performance.md` | This documentation |

## Usage Examples

```bash
# CLI one-shot
uv run python cli.py --agent performance --prompt "What is the current system status? Check memory pools and CPU usage."

# Interactive REPL
uv run python cli.py --agent performance

# Collection Services check
uv run python cli.py --agent performance --prompt "Show me the Collection Services configuration and category intervals"

# Discovery test
uv run python cli.py --agent performance --prompt "What other performance services are available beyond your built-in tools?"
```

## Factory Repeatability

This agent was built using the iAssist factory pattern. To create the next category agent:

1. Query `SERVICES_INFO WHERE SERVICE_CATEGORY = '{NEXT}'`
2. Curate 5-10 highest-value services → `tools/<slug>.yaml`
3. `uv run python parse_mcp_tools.py`
4. Create `agents/<slug>_agent.py` with curated + `service_discovery` + SQL_TOOLS
5. Register in `app/main.py` + `cli.py`
6. Add tests + docs using the template
