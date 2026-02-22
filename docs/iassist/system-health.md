# System Health Agent — iAssist SQL Services

## Overview

- **Agent ID:** `ibmi-system-health`
- **Name:** IBM i System Health
- **Domain:** System Health
- **Learning Namespace:** `health`
- **Toolsets:** `system_health` + `service_discovery`
- **Service Category:** `SYSTEM HEALTH` (from `QSYS2.SERVICES_INFO`)

## Architecture: Curated + Discovery

The system-health agent follows the iAssist factory pattern:

1. **5 curated YAML tools** — highest-value, pre-optimized read-only operations for health assessment
2. **Service discovery tool** — queries `QSYS2.SERVICES_INFO` for the SYSTEM HEALTH category
3. **Dynamic SQL capability** — `execute_sql` / `validate_query` / `describe_sql_object` pipeline
4. **Instructions with precedence**: curated tools → discovery → custom SQL

## Service Catalog

4 services exist in the SYSTEM HEALTH category. We curate 5 tools (some derived from system-wide views).

```sql
SELECT SERVICE_NAME, SERVICE_SCHEMA_NAME, SQL_OBJECT_TYPE, EXAMPLE
  FROM QSYS2.SERVICES_INFO
  WHERE SERVICE_CATEGORY = 'SYSTEM HEALTH'
  ORDER BY SQL_OBJECT_TYPE, SERVICE_NAME
```

### Curated Tools (5)

| # | Tool Name | Source Service | SQL Type | Purpose |
|---|-----------|---------------|----------|---------|
| 1 | `get_system_status_detail` | `QSYS2.SYSTEM_STATUS` | TABLE FUNCTION | CPU, memory, jobs, overall metrics |
| 2 | `list_disk_units` | Derived | VIEW | Physical disk health and status |
| 3 | `list_asp_info` | Derived | VIEW | Storage pool capacity and utilization |
| 4 | `get_system_values_health` | `QSYS2.SYSTEM_VALUE_INFO` | VIEW | Key configuration parameters |
| 5 | `get_tcp_ip_info` | Derived | VIEW | Network connection status |

### Not Curated (available via discovery + dynamic SQL)

- Some SYSTEM HEALTH services overlap with curated system-health tools; remaining services in the category are available via discovery and dynamic SQL.
- Write or management operations can be discovered and presented to the user for confirmation.

## Tool Precedence

1. **Curated tools** — pre-optimized, guardrailed, always prefer these
2. **Service discovery** — `list_sql_services('SYSTEM HEALTH')` for additional services
3. **Dynamic SQL** — `validate_query` → `execute_sql` as last resort
4. **Write operations** — generate SQL and present to user for confirmation

## Workflow

```
1. System overview
   get_system_status_detail → CPU, memory, job counts

2. Storage assessment
   list_asp_info → capacity and utilization
   list_disk_units → physical disk health

3. Configuration review
   get_system_values_health → key system value parameters

4. Network check
   get_tcp_ip_info → connection status

5. Generate health report
   Summarize findings across all checks

6. Advanced investigation
   list_sql_services('SYSTEM HEALTH') → validate_query → execute_sql
```

## Files

| File | Purpose |
|------|---------|
| `tools/system-health.yaml` | 5 curated tool definitions |
| `tools/service-discovery.yaml` | Shared discovery tool |
| `agents/system_health_agent.py` | Agent + team member |
| `docs/iassist/system-health.md` | This documentation |

## Usage Examples

```bash
# CLI one-shot
uv run python cli.py --agent system-health --prompt "Give me a full system health check. How's everything looking?"

# Interactive REPL
uv run python cli.py --agent system-health

# Storage focus
uv run python cli.py --agent system-health --prompt "Check disk status and ASP utilization"

# Discovery test
uv run python cli.py --agent system-health --prompt "What other system health services are available beyond your built-in tools?"
```

## Factory Repeatability

This agent was built using the iAssist factory pattern. To create the next category agent:

1. Query `SERVICES_INFO WHERE SERVICE_CATEGORY = '{NEXT}'`
2. Curate 5-10 highest-value services → `tools/<slug>.yaml`
3. `uv run python parse_mcp_tools.py`
4. Create `agents/<slug>_agent.py` with curated + `service_discovery` + SQL_TOOLS
5. Register in `app/main.py` + `cli.py`
6. Add tests + docs using the template
