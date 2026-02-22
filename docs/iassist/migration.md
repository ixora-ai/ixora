# Migration Monitor Agent — iAssist SQL Services

## Overview

- **Agent ID:** `ibmi-migration`
- **Name:** IBM i Migration Monitor
- **Domain:** migration
- **Learning Namespace:** `migration`
- **Toolset:** `migration_monitoring`
- **Service Category:** `MIGRATE WHILE ACTIVE` (from `QSYS2.SERVICES_INFO`)

## Service Catalog

Query to discover all services in this category:

```sql
SELECT SERVICE_NAME, SERVICE_SCHEMA_NAME, SQL_OBJECT_TYPE, EXAMPLE
  FROM QSYS2.SERVICES_INFO
  WHERE SERVICE_CATEGORY = 'MIGRATE WHILE ACTIVE'
  ORDER BY SQL_OBJECT_TYPE, SERVICE_NAME
```

### Curated Tools

| # | Tool Name | Source Service | SQL Type | Notes |
|---|-----------|---------------|----------|-------|
| 1 | `get_migration_manager_info` | `QSYS2.MIGRATION_MANAGER_INFO` | VIEW | Overall environment status |
| 2 | `list_library_migration` | `QSYS2.LIBRARY_MIGRATION_LIST` | VIEW | Track library objects in flight |
| 3 | `list_ifs_migration` | `QSYS2.IFS_MIGRATION_LIST` | VIEW | Track IFS objects in flight |
| 4 | `list_migrated_libraries` | `QSYS2.MIGRATED_LIBRARY` | VIEW | Verify completed library migrations |
| 5 | `list_migrated_ifs` | `QSYS2.MIGRATED_IFS` | VIEW | Verify completed IFS migrations |
| 6 | `get_data_compression_factor` | `SYSIBMADM.DATA_COMPRESSION_FACTOR` | TABLE | Compression factors for data transfer |
| 7 | `estimate_final_sync_time` | `QSYS2.ESTIMATE_FINAL_SYNCHRONIZATION_TIME` | TABLE FUNCTION | Estimate cutover synchronization time |
| 8 | `check_migration_network_bandwidth` | `QSYS2.MIGRATION_NETWORK_BANDWIDTH` | TABLE FUNCTION | Test bandwidth to copy node |

### Not Curated (available via discovery + dynamic SQL)

- `QSYS2.CHANGE_MIGRATION_MANAGER` — Write procedure (setup/configure migration manager)

## Tool Precedence

1. **Curated tools** — pre-optimized, guardrailed, always prefer these
2. **Service discovery** — `list_sql_services('MIGRATE WHILE ACTIVE')` for additional services
3. **Dynamic SQL** — `validate_query` → `execute_sql` as last resort
4. **Write operations** — generate SQL and present to user for confirmation

## Files

| File | Purpose |
|------|---------|
| `tools/migration.yaml` | Curated tool definitions |
| `agents/migration_agent.py` | Agent + team member |
| `tests/test_migration_tools.py` | Tool-specific tests |
| `docs/iassist/migration.md` | This documentation |

## Usage Examples

```bash
# CLI
uv run python cli.py --agent migration --prompt "Show me the migration environment status"

# Interactive REPL
uv run python cli.py --agent migration
```
