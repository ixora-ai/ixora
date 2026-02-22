# Spool File Management Agent — iAssist SQL Services

## Overview

- **Agent ID:** `ibmi-spool-management`
- **Name:** IBM i Spool File Manager
- **Domain:** Spool / Output Management
- **Learning Namespace:** `spool`
- **Toolsets:** `spool_management` + `service_discovery`
- **Service Category:** `SPOOL` (from `QSYS2.SERVICES_INFO`)

## Architecture: Curated + Discovery

The spool agent follows the iAssist factory pattern:

1. **7 curated YAML tools** — highest-value, pre-optimized read-only operations
2. **Service discovery tool** — queries `QSYS2.SERVICES_INFO` for the SPOOL category
3. **Dynamic SQL capability** — `execute_sql` / `validate_query` / `describe_sql_object` pipeline
4. **Instructions with precedence**: curated tools → discovery → custom SQL

## Service Catalog

9 services exist in the SPOOL category. We curate 7 as read-only tools.

### Curated Tools (7)

| # | Tool Name | Source Service | SQL Type | Purpose |
|---|-----------|---------------|----------|---------|
| 1 | `list_output_queues` | `QSYS2.OUTPUT_QUEUE_INFO` | VIEW | Find output queues and their status |
| 2 | `list_output_queue_entries` | `QSYS2.OUTPUT_QUEUE_ENTRIES` | TABLE FUNCTION | List spool files in a specific queue (detailed) |
| 3 | `list_output_queue_entries_basic` | `QSYS2.OUTPUT_QUEUE_ENTRIES_BASIC` | VIEW | List spool files system-wide (lightweight) |
| 4 | `get_spooled_file_info` | `QSYS2.SPOOLED_FILE_INFO` | TABLE FUNCTION | Detailed spool file attributes for a job |
| 5 | `read_spooled_file_data` | `SYSTOOLS.SPOOLED_FILE_DATA` | TABLE FUNCTION | Read actual content from a spool file |
| 6 | `top_spool_consumers` | Derived (GROUP BY on BASIC view) | Aggregation | Identify top storage consumers by user |
| 7 | `get_printer_file_info` | `QSYS2.SYSTABLES` (FILE_TYPE='P') | VIEW | List printer file definitions |

### Not Curated (available via discovery + dynamic SQL)

- **SYSTOOLS.GENERATE_PDF** — Write operation (converts spool to PDF in IFS). Agent generates the CALL statement for user review.
- **SYSTOOLS.DELETE_OLD_SPOOLED_FILES** — Destructive operation. Agent generates the CALL statement with safety warnings.
- **QSYS2.OUTPUT_QUEUE_ENTRIES** (VIEW variant) — Covered by the BASIC view tool.

## Tool Precedence

1. **Curated tools** — pre-optimized, guardrailed, always prefer these
2. **Service discovery** — `list_sql_services('SPOOL')` for additional services
3. **Dynamic SQL** — `validate_query` → `execute_sql` as last resort
4. **Write operations** — generate SQL and present to user for confirmation

## Workflow

```
1. Analyze output queues
   list_output_queues → list_output_queue_entries

2. Inspect spool files
   get_spooled_file_info → read_spooled_file_data

3. Storage analysis
   top_spool_consumers

4. Advanced operations
   list_sql_services('SPOOL') → validate_query → execute_sql
```

## Files

| File | Purpose |
|------|---------|
| `tools/spool.yaml` | 7 curated tool definitions |
| `tools/service-discovery.yaml` | Shared discovery tool |
| `agents/spool_agent.py` | Agent + team member |
| `tests/test_spool_tools.py` | Spool-specific tests |
| `docs/iassist/spool.md` | This documentation |

## Usage Examples

```bash
# CLI one-shot
uv run python cli.py --agent spool --prompt "Show me the output queues with the most spooled files"

# Interactive REPL
uv run python cli.py --agent spool

# Discovery test
uv run python cli.py --agent spool --prompt "What other spool services are available beyond your built-in tools?"
```

## Factory Repeatability

This agent was built using the iAssist factory pattern. To create the next category agent:

1. Query `SERVICES_INFO WHERE SERVICE_CATEGORY = '{NEXT}'`
2. Curate 5-10 highest-value services → `tools/<slug>.yaml`
3. `uv run python parse_mcp_tools.py`
4. Create `agents/<slug>_agent.py` with curated + `service_discovery` + SQL_TOOLS
5. Register in `app/main.py` + `cli.py`
6. Add tests + docs using the template
