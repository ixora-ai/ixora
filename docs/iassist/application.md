# Application Services Agent — iAssist SQL Services

## Overview

- **Agent ID:** `ibmi-application-services`
- **Name:** IBM i Application Services
- **Domain:** Application Objects
- **Learning Namespace:** `application`
- **Toolsets:** `application_services` + `service_discovery`
- **Service Category:** `APPLICATION` (from `QSYS2.SERVICES_INFO`)

## Architecture: Curated + Discovery

The application agent follows the iAssist factory pattern:

1. **8 curated YAML tools** — highest-value, pre-optimized read-only operations
2. **Service discovery tool** — queries `QSYS2.SERVICES_INFO` for the APPLICATION category
3. **Dynamic SQL capability** — `execute_sql` / `validate_query` / `describe_sql_object` pipeline
4. **Instructions with precedence**: curated tools → discovery → custom SQL

## Service Catalog

45 services exist in the APPLICATION category. We curate 8 as read-only tools.

### Curated Tools (8)

| # | Tool Name | Source Service | SQL Type | Purpose |
|---|-----------|---------------|----------|---------|
| 1 | `list_commands` | `QSYS2.COMMAND_INFO` | VIEW | Find CL commands and their attributes |
| 2 | `list_data_areas` | `QSYS2.DATA_AREA_INFO` | VIEW | List data areas with values across libraries |
| 3 | `get_data_area_value` | `QSYS2.DATA_AREA_INFO` | TABLE FUNCTION | Get a specific data area value by name |
| 4 | `list_data_queues` | `QSYS2.DATA_QUEUE_INFO` | VIEW | Find data queues and their message counts |
| 5 | `list_environment_variables` | `QSYS2.ENVIRONMENT_VARIABLE_INFO` | VIEW | List system or job environment variables |
| 6 | `list_programs` | `QSYS2.PROGRAM_INFO` | VIEW | Inventory ILE/OPM programs in a library |
| 7 | `list_exit_programs` | `QSYS2.EXIT_PROGRAM_INFO` | VIEW | List registered exit programs for exit points |
| 8 | `list_watches` | `QSYS2.WATCH_INFO` | VIEW | Monitor watch sessions and service monitors |

### Not Curated (available via discovery + dynamic SQL)

- **QSYS2.QCMDEXC** — Execute CL commands (write operation, confirm first)
- **QSYS2.SEND_DATA_QUEUE** — Send messages to data queue (write operation)
- **QSYS2.CLEAR_DATA_QUEUE** — Clear data queue entries (destructive, confirm first)
- **QSYS2.ACTIVATION_GROUP_INFO** — Activation group details for a job (requires internal job ID)
- **QSYS2.STACK_INFO** — Call stack for a job
- **QSYS2.DATA_QUEUE_ENTRIES** — Peek at data queue messages
- **QSYS2.BINDING_DIRECTORY_INFO** — Binding directory entries
- **QSYS2.BOUND_MODULE_INFO** — Bound module details
- **QSYS2.BOUND_SRVPGM_INFO** — Bound service program details
- **QSYS2.PROGRAM_EXPORT_IMPORT_INFO** — Program export/import symbols
- **QSYS2.EXIT_POINT_INFO** — Exit point definitions
- **QSYS2.DB_TRANSACTION_INFO** — Database transaction info
- **QSYS2.USER_INDEX_INFO** — User index attributes
- **QSYS2.USER_SPACE_INFO** — User space attributes
- **QSYS2.SERVICES_INFO** — Service catalog (meta)
- **SYSTOOLS.GENERATE_SPREADSHEET** — Create spreadsheets (write operation)
- **SYSTOOLS.SEND_EMAIL** — Send email (write operation)
- **SYSTOOLS.LPRINTF** — Write to job log (write operation)
- **SYSTOOLS.SPLIT** — String splitting utility
- **SYSTOOLS.ERRNO_INFO** — Error number information
- **SYSTOOLS.GETENV / PUTENV** — Get/set environment variables (PUTENV is write)

## Tool Precedence

1. **Curated tools** — pre-optimized, guardrailed, always prefer these
2. **Service discovery** — `list_sql_services('APPLICATION')` for additional services
3. **Dynamic SQL** — `validate_query` → `execute_sql` as last resort
4. **Write operations** — generate SQL and present to user for confirmation

## Workflow

```
1. Discover commands
   list_commands

2. Inspect data areas
   list_data_areas → get_data_area_value

3. Check data queues
   list_data_queues

4. Review environment
   list_environment_variables

5. Inventory programs
   list_programs

6. Audit exit programs
   list_exit_programs

7. Monitor watches
   list_watches

8. Advanced operations
   list_sql_services('APPLICATION') → validate_query → execute_sql
```

## Files

| File | Purpose |
|------|---------|
| `tools/application.yaml` | 8 curated tool definitions |
| `tools/service-discovery.yaml` | Shared discovery tool |
| `agents/application_agent.py` | Agent + team member |
| `tests/test_application_tools.py` | Application-specific tests |
| `docs/iassist/application.md` | This documentation |

## Usage Examples

```bash
# CLI one-shot
uv run python cli.py --agent application --prompt "Show me the data areas in QGPL library"

# Interactive REPL
uv run python cli.py --agent application

# Discovery test
uv run python cli.py --agent application --prompt "What other application services are available beyond your built-in tools?"
```

## Factory Repeatability

This agent was built using the iAssist factory pattern. To create the next category agent:

1. Query `SERVICES_INFO WHERE SERVICE_CATEGORY = '{NEXT}'`
2. Curate 5-10 highest-value services → `tools/<slug>.yaml`
3. `uv run python parse_mcp_tools.py`
4. Create `agents/<slug>_agent.py` with curated + `service_discovery` + SQL_TOOLS
5. Register in `app/main.py` + `cli.py`
6. Add tests + docs using the template
