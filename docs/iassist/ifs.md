# IFS Navigator Agent — iAssist SQL Services

## Overview

- **Agent ID:** `ibmi-ifs-navigator`
- **Name:** IBM i IFS Navigator
- **Domain:** IFS / File System
- **Learning Namespace:** `nav`
- **Toolsets:** `ifs_operations` + `service_discovery`
- **Service Category:** `IFS` (from `QSYS2.SERVICES_INFO`)

## Architecture: Curated + Discovery

The ifs agent follows the iAssist factory pattern:

1. **3 curated YAML tools** — highest-value, pre-optimized read-only operations
2. **Service discovery tool** — queries `QSYS2.SERVICES_INFO` for the IFS category
3. **Dynamic SQL capability** — `execute_sql` / `validate_query` / `describe_sql_object` pipeline
4. **Instructions with precedence**: curated tools → discovery → custom SQL

## Service Catalog

12 services exist in the IFS category. We curate 3 as read-only tools.

### Curated Tools (3)

| # | Tool Name | Source Service | SQL Type | Purpose |
|---|-----------|---------------|----------|---------|
| 1 | `list_ifs_directory` | `QSYS2.IFS_OBJECT_STATISTICS` | TABLE FUNCTION | List contents of an IFS directory |
| 2 | `get_ifs_object_info` | `QSYS2.IFS_OBJECT_STATISTICS` | TABLE FUNCTION | Detailed metadata for a file or directory |
| 3 | `search_ifs_by_name` | `QSYS2.IFS_OBJECT_STATISTICS` | TABLE FUNCTION | Search for files by name pattern |

### Not Curated (available via discovery + dynamic SQL)

- **QSYS2.IFS_WRITE** — Write data to an IFS file (write operation, confirm first)
- **QSYS2.IFS_READ** — Read contents of an IFS stream file (requires path context)
- **QSYS2.CREATE_DIRECTORY** — Create a new IFS directory (write operation, confirm first)
- **QSYS2.COPY_IFS_OBJECT** — Copy an IFS object to a new location (write operation, confirm first)
- **QSYS2.REMOVE_IFS_OBJECT** — Remove an IFS object (destructive, confirm first)
- **QSYS2.RENAME_IFS_OBJECT** — Rename or move an IFS object (write operation, confirm first)
- **QSYS2.IFS_OBJECT_PRIVILEGES** — IFS object authority and permissions
- **QSYS2.IFS_OBJECT_OWNERSHIP** — IFS object ownership details
- **QSYS2.SET_IFS_OBJECT_AUTHORITY** — Change IFS object authorities (write operation, confirm first)

## Tool Precedence

1. **Curated tools** — pre-optimized, guardrailed, always prefer these
2. **Service discovery** — `list_sql_services('IFS')` for additional services
3. **Dynamic SQL** — `validate_query` → `execute_sql` as last resort
4. **Write operations** — generate SQL and present to user for confirmation

## Workflow

```
1. Browse directories
   list_ifs_directory

2. Inspect files
   get_ifs_object_info

3. Search by name
   search_ifs_by_name

4. Advanced operations
   list_sql_services('IFS') → validate_query → execute_sql
```

## Files

| File | Purpose |
|------|---------|
| `tools/ifs-operations.yaml` | 3 curated tool definitions |
| `tools/service-discovery.yaml` | Shared discovery tool |
| `agents/ifs_agent.py` | Agent + team member |
| `docs/iassist/ifs.md` | This documentation |

## Usage Examples

```bash
# CLI one-shot
uv run python cli.py --agent ifs --prompt "What's in the /home directory on this system?"

# Interactive REPL
uv run python cli.py --agent ifs

# Discovery test
uv run python cli.py --agent ifs --prompt "What other IFS services are available beyond your built-in tools?"
```

## Factory Repeatability

This agent was built using the iAssist factory pattern. To create the next category agent:

1. Query `SERVICES_INFO WHERE SERVICE_CATEGORY = '{NEXT}'`
2. Curate 5-10 highest-value services → `tools/<slug>.yaml`
3. `uv run python parse_mcp_tools.py`
4. Create `agents/<slug>_agent.py` with curated + `service_discovery` + SQL_TOOLS
5. Register in `app/main.py` + `cli.py`
6. Add tests + docs using the template
