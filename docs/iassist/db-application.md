# Database Application Agent — iAssist SQL Services

## Overview

- **Agent ID:** `ibmi-db-application`
- **Name:** IBM i Database Application
- **Domain:** db-application
- **Learning Namespace:** `db_app`
- **Toolset:** `db_application`
- **Service Category:** `DATABASE-APPLICATION` (from `QSYS2.SERVICES_INFO`)

## Service Catalog

Query to discover all services in this category:

```sql
SELECT SERVICE_NAME, SERVICE_SCHEMA_NAME, SQL_OBJECT_TYPE, EXAMPLE
  FROM QSYS2.SERVICES_INFO
  WHERE SERVICE_CATEGORY = 'DATABASE-APPLICATION'
  ORDER BY SQL_OBJECT_TYPE, SERVICE_NAME
```

9 services exist in the DATABASE-APPLICATION category. We curate 4 as read-only tools.

### Curated Tools (4)

| # | Tool Name | Source Service | SQL Type | Purpose |
|---|-----------|---------------|----------|---------|
| 1 | `list_sql_error_log` | `QSYS2.SQL_ERROR_LOG` | VIEW | Query SQL errors logged by the system |
| 2 | `parse_sql_statement` | `QSYS2.PARSE_STATEMENT` | TABLE FUNCTION | Extract referenced tables/objects from SQL text |
| 3 | `get_sqlcode_info` | `SYSTOOLS.SQLCODE_INFO` | TABLE FUNCTION | Look up message text and details for an SQLCODE |
| 4 | `delimit_name` | `QSYS2.DELIMIT_NAME` | SCALAR FUNCTION | Properly quote/delimit a SQL identifier |

### Not Curated (available via discovery + dynamic SQL)

- `QSYS2.OVERRIDE_QAQQINI` — Write operation: temporarily overrides QAQQINI options
- `QSYS2.OVERRIDE_TABLE` — Write operation: overrides table I/O settings
- `SYSPROC.WLM_SET_CLIENT_INFO` — Write operation: sets workload management client info
- `SYSIBMADM.SELFCODES` — Global variable (not a callable service)
- `SYSIBMADM.VALIDATE_SELF` — Niche: validates SQLCODE strings for SELF configuration

## Tool Precedence

1. **Curated tools** — pre-optimized, guardrailed, always prefer these
2. **Service discovery** — `list_sql_services('DATABASE-APPLICATION')` for additional services
3. **Dynamic SQL** — `validate_query` -> `execute_sql` as last resort
4. **Write operations** — generate SQL and present to user for confirmation

## Workflow

```
1. Error investigation
   list_sql_error_log -> get_sqlcode_info

2. Statement analysis
   parse_sql_statement

3. SQLCODE reference
   get_sqlcode_info

4. SQL development
   delimit_name

5. Advanced operations
   list_sql_services('DATABASE-APPLICATION') -> validate_query -> execute_sql
```

## Files

| File | Purpose |
|------|---------|
| `tools/db-application.yaml` | 4 curated tool definitions |
| `agents/db_application_agent.py` | Agent + team member |
| `tests/test_db_application_tools.py` | Tool-specific tests |
| `docs/iassist/db-application.md` | This documentation |

## Usage Examples

```bash
# CLI one-shot
uv run python cli.py --agent db-application --prompt "Show me recent SQL errors and explain what SQLCODE -204 means"

# Interactive REPL
uv run python cli.py --agent db-application

# Statement analysis
uv run python cli.py --agent db-application --prompt "Parse this SQL and tell me what tables it references: SELECT * FROM TOYSTORE.ORDERS JOIN TOYSTORE.CUSTOMERS ON ..."
```
