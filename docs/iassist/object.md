# Object Navigator Agent — iAssist SQL Services

## Overview

- **Agent ID:** `ibmi-object-navigator`
- **Name:** IBM i Object Navigator
- **Domain:** Object Management
- **Learning Namespace:** `nav`
- **Toolsets:** `object_management` + `service_discovery`
- **Service Category:** `LIBRARIAN` (from `QSYS2.SERVICES_INFO`)

## Architecture: Curated + Discovery

The object agent follows the iAssist factory pattern:

1. **4 curated YAML tools** — highest-value, pre-optimized read-only operations
2. **Service discovery tool** — queries `QSYS2.SERVICES_INFO` for the LIBRARIAN category
3. **Dynamic SQL capability** — `execute_sql` / `validate_query` / `describe_sql_object` pipeline
4. **Instructions with precedence**: curated tools → discovery → custom SQL

## Service Catalog

5 services exist in the LIBRARIAN category. We curate 4 as read-only tools.

### Curated Tools (4)

| # | Tool Name | Source Service | SQL Type | Purpose |
|---|-----------|---------------|----------|---------|
| 1 | `list_objects_in_library` | `QSYS2.OBJECT_STATISTICS` | TABLE FUNCTION | List objects in a library by type |
| 2 | `get_object_authority` | `QSYS2.OBJECT_PRIVILEGES` | VIEW | Check object and data authorities |
| 3 | `get_object_locks` | `QSYS2.OBJECT_LOCK_INFO` | VIEW | See active locks and holding jobs |
| 4 | `list_libraries` | `QSYS2.OBJECT_STATISTICS` | TABLE FUNCTION | Find libraries with pattern filtering |

### Not Curated (available via discovery + dynamic SQL)

- **QSYS2.LIBRARY_LIST_INFO** — Current library list configuration for a job (requires job context)

## Tool Precedence

1. **Curated tools** — pre-optimized, guardrailed, always prefer these
2. **Service discovery** — `list_sql_services('LIBRARIAN')` for additional services
3. **Dynamic SQL** — `validate_query` → `execute_sql` as last resort
4. **Write operations** — generate SQL and present to user for confirmation

## Workflow

```
1. Discover libraries
   list_libraries

2. Explore objects
   list_objects_in_library

3. Check authorities
   get_object_authority

4. Analyze locks
   get_object_locks

5. Advanced operations
   list_sql_services('LIBRARIAN') → validate_query → execute_sql
```

## Files

| File | Purpose |
|------|---------|
| `tools/object-management.yaml` | 4 curated tool definitions |
| `tools/service-discovery.yaml` | Shared discovery tool |
| `agents/object_agent.py` | Agent + team member |
| `docs/iassist/object.md` | This documentation |

## Usage Examples

```bash
# CLI one-shot
uv run python cli.py --agent object --prompt "What libraries are on this system? Show me the ones starting with Q."

# Interactive REPL
uv run python cli.py --agent object

# Discovery test
uv run python cli.py --agent object --prompt "What other librarian services are available beyond your built-in tools?"
```

## Factory Repeatability

This agent was built using the iAssist factory pattern. To create the next category agent:

1. Query `SERVICES_INFO WHERE SERVICE_CATEGORY = '{NEXT}'`
2. Curate 5-10 highest-value services → `tools/<slug>.yaml`
3. `uv run python parse_mcp_tools.py`
4. Create `agents/<slug>_agent.py` with curated + `service_discovery` + SQL_TOOLS
5. Register in `app/main.py` + `cli.py`
6. Add tests + docs using the template
