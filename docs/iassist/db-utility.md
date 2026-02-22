# Database Utility Agent — iAssist SQL Services

## Overview

- **Agent ID:** `ibmi-db-utility`
- **Name:** IBM i Database Utility
- **Domain:** db-utility
- **Learning Namespace:** `db_util`
- **Toolset:** `db_utility`
- **Service Category:** `DATABASE-UTILITY` (from `QSYS2.SERVICES_INFO`)

## Service Catalog

Query to discover all services in this category:

```sql
SELECT SERVICE_NAME, SERVICE_SCHEMA_NAME, SQL_OBJECT_TYPE, EXAMPLE
  FROM QSYS2.SERVICES_INFO
  WHERE SERVICE_CATEGORY = 'DATABASE-UTILITY'
  ORDER BY SQL_OBJECT_TYPE, SERVICE_NAME
```

18 services exist in the DATABASE-UTILITY category. We curate 6 as read-only tools.

### Curated Tools (6)

| # | Tool Name | Source Service | SQL Type | Purpose |
|---|-----------|---------------|----------|---------|
| 1 | `list_sysfiles` | `QSYS2.SYSFILES` | VIEW | Inventory database files and their attributes in a library |
| 2 | `get_member_statistics` | `QSYS2.SYSMEMBERSTAT` | VIEW | Member-level row counts, sizes, and timestamps |
| 3 | `analyze_catalog` | `QSYS2.ANALYZE_CATALOG` | TABLE FUNCTION | Check for catalog inconsistencies in a library |
| 4 | `compare_file` | `QSYS2.COMPARE_FILE` | TABLE FUNCTION | Compare structure and data between two file copies |
| 5 | `find_related_objects` | `SYSTOOLS.RELATED_OBJECTS` | TABLE FUNCTION | Find all dependents of a file (views, indexes, triggers) |
| 6 | `validate_data` | `SYSTOOLS.VALIDATE_DATA` | TABLE FUNCTION | Check data integrity within a file |

### Not Curated (available via discovery + dynamic SQL)

- `QSYS2.CANCEL_SQL` — Admin operation: cancels active SQL in a job
- `QSYS2.GENERATE_SQL` — Write operation: generates DDL for database objects
- `QSYS2.GENERATE_SQL_OBJECTS` — Write operation: generates ordered DDL for multiple objects
- `QSYS2.RESTART_IDENTITY` — Write operation: restarts identity column values
- `QSYS2.SWAP_DYNUSRPRF` — Admin operation: swaps dynamic user profile setting
- `SYSTOOLS.CHECK_SYSCST` — Cross-partition constraint comparison (requires remote system)
- `SYSTOOLS.CHECK_SYSROUTINE` — Cross-partition routine comparison (requires remote system)
- `QSYS2.DUMP_SQL_CURSORS` — Dumps active SQL cursors for a job
- `QSYS2.END_IDLE_SQE_THREADS` — Admin operation: ends idle SQE threads
- `QSYS2.EXTRACT_STATEMENTS` — Extracts SQL statements from plan cache
- `QSYS2.FIND_AND_CANCEL_QSQSRVR_SQL` — Admin operation: finds and cancels SQL server mode SQL
- `QSYS2.FIND_QSQSRVR_JOBS` — Finds SQL server mode jobs for an application

## Tool Precedence

1. **Curated tools** — pre-optimized, guardrailed, always prefer these
2. **Service discovery** — `list_sql_services('DATABASE-UTILITY')` for additional services
3. **Dynamic SQL** — `validate_query` -> `execute_sql` as last resort
4. **Write operations** — generate SQL and present to user for confirmation

## Workflow

```
1. File inventory
   list_sysfiles -> get_member_statistics

2. Catalog health
   analyze_catalog

3. File comparison
   compare_file

4. Impact analysis
   find_related_objects

5. Data quality
   validate_data

6. Advanced operations
   list_sql_services('DATABASE-UTILITY') -> validate_query -> execute_sql
```

## Files

| File | Purpose |
|------|---------|
| `tools/db-utility.yaml` | 6 curated tool definitions |
| `agents/db_utility_agent.py` | Agent + team member |
| `tests/test_db_utility_tools.py` | Tool-specific tests |
| `docs/iassist/db-utility.md` | This documentation |

## Usage Examples

```bash
# CLI one-shot
uv run python cli.py --agent db-utility --prompt "List all files in library QIWS and show their member statistics"

# Interactive REPL
uv run python cli.py --agent db-utility

# Impact analysis
uv run python cli.py --agent db-utility --prompt "What objects depend on the ORDERS file in APPLIB?"
```
