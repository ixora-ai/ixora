# Backup & Recovery Agent — iAssist SQL Services

## Overview

- **Agent ID:** `ibmi-backup-recovery`
- **Name:** IBM i Backup & Recovery
- **Domain:** Backup / Recovery
- **Learning Namespace:** `backup`
- **Toolsets:** `backup_recovery` + `service_discovery`
- **Service Category:** `BACKUP AND RECOVERY` (from `QSYS2.SERVICES_INFO`)

## Architecture: Curated + Discovery

The backup agent follows the iAssist factory pattern:

1. **5 curated YAML tools** — all read-only operations covering save files and media
2. **Service discovery tool** — queries `QSYS2.SERVICES_INFO` for the BACKUP AND RECOVERY category
3. **Dynamic SQL capability** — `execute_sql` / `validate_query` / `describe_sql_object` pipeline
4. **Instructions with precedence**: curated tools → discovery → custom SQL

## Service Catalog

5 services exist in the BACKUP AND RECOVERY category. All are read-only and curated.

### Curated Tools (5)

| # | Tool Name | Source Service | SQL Type | Purpose |
|---|-----------|---------------|----------|---------|
| 1 | `get_save_file_info` | `QSYS2.SAVE_FILE_INFO` | VIEW | Save file history and metadata |
| 2 | `get_save_file_objects_view` | `QSYS2.SAVE_FILE_OBJECTS` | VIEW | Search saved objects across all save files |
| 3 | `get_save_file_objects_detail` | `QSYS2.SAVE_FILE_OBJECTS` | TABLE FUNCTION | List objects in a specific save file |
| 4 | `get_media_library_info` | `QSYS2.MEDIA_LIBRARY_INFO` | VIEW | Tape library device status |
| 5 | `get_tape_cartridge_info` | `QSYS2.TAPE_CARTRIDGE_INFO` | VIEW | Tape cartridge inventory and status |

### Not Curated

All services in this category are curated. No write operations exist in the BACKUP AND RECOVERY category.

## Tool Precedence

1. **Curated tools** — pre-optimized, guardrailed, always prefer these
2. **Service discovery** — `list_sql_services('BACKUP AND RECOVERY')` for additional services
3. **Dynamic SQL** — `validate_query` → `execute_sql` as last resort
4. **Write operations** — generate SQL and present to user for confirmation

## Workflow

```
1. Backup audit
   get_save_file_info (filter by library or source)

2. Object recovery
   get_save_file_objects_view (broad search) → get_save_file_objects_detail (specific save file)

3. Media inventory
   get_media_library_info → get_tape_cartridge_info

4. Advanced operations
   list_sql_services('BACKUP AND RECOVERY') → validate_query → execute_sql
```

## Files

| File | Purpose |
|------|---------|
| `tools/backup.yaml` | 5 curated tool definitions |
| `tools/service-discovery.yaml` | Shared discovery tool |
| `agents/backup_agent.py` | Agent + team member |
| `tests/test_backup_tools.py` | Backup-specific tests |
| `docs/iassist/backup.md` | This documentation |

## Usage Examples

```bash
# CLI one-shot
uv run python cli.py --agent backup --prompt "Show me recent save files and their backup history"

# Interactive REPL
uv run python cli.py --agent backup

# Discovery test
uv run python cli.py --agent backup --prompt "What backup and recovery services are available beyond your built-in tools?"
```

## Factory Repeatability

This agent was built using the iAssist factory pattern. To create the next category agent:

1. Query `SERVICES_INFO WHERE SERVICE_CATEGORY = '{NEXT}'`
2. Curate 5-10 highest-value services → `tools/<slug>.yaml`
3. `uv run python parse_mcp_tools.py`
4. Create `agents/<slug>_agent.py` with curated + `service_discovery` + SQL_TOOLS
5. Register in `app/main.py` + `cli.py`
6. Add tests + docs using the template
