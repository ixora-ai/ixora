# Message Queue Monitor Agent — iAssist SQL Services

## Overview

- **Agent ID:** `ibmi-message-queue`
- **Name:** IBM i Message Queue Monitor
- **Domain:** Message Handling
- **Learning Namespace:** `nav`
- **Toolsets:** `message_queue` + `service_discovery`
- **Service Category:** `MESSAGE HANDLING` (from `QSYS2.SERVICES_INFO`)

## Architecture: Curated + Discovery

The message queue monitor agent follows the iAssist factory pattern:

1. **3 curated YAML tools** — highest-value, pre-optimized read-only operations
2. **Service discovery tool** — queries `QSYS2.SERVICES_INFO` for the MESSAGE HANDLING category
3. **Dynamic SQL capability** — `execute_sql` / `validate_query` / `describe_sql_object` pipeline
4. **Instructions with precedence**: curated tools → discovery → custom SQL

## Service Catalog

8 services exist in the MESSAGE HANDLING category. We curate 3 as read-only tools.

### Curated Tools (3)

| # | Tool Name | Source Service | SQL Type | Purpose |
|---|-----------|---------------|----------|---------|
| 1 | `read_message_queue` | `QSYS2.MESSAGE_QUEUE_INFO` | VIEW | Read messages from a queue (default: QSYSOPR) |
| 2 | `get_history_log` | `QSYS2.HISTORY_LOG_INFO` | VIEW | Browse recent system history log entries |
| 3 | `search_history_log` | `QSYS2.HISTORY_LOG_INFO` | VIEW | Search history log by message ID or text |

### Not Curated (available via discovery + dynamic SQL)

- **QSYS2.REPLY_MESSAGE** — Reply to an inquiry message (write operation, confirm first)
- **QSYS2.SEND_MESSAGE** — Send a message to a message queue (write operation, confirm first)
- **QSYS2.SEND_BREAK_MESSAGE** — Send a break message to a workstation (write operation, confirm first)
- **QSYS2.MESSAGE_FILE_DATA** — Message file definitions and text
- **QSYS2.JOBLOG_INFO** — Job-specific message log (also used by job agent)

## Tool Precedence

1. **Curated tools** — pre-optimized, guardrailed, always prefer these
2. **Service discovery** — `list_sql_services('MESSAGE HANDLING')` for additional services
3. **Dynamic SQL** — `validate_query` → `execute_sql` as last resort
4. **Write operations** — generate SQL and present to user for confirmation

## Workflow

```
1. Check QSYSOPR
   read_message_queue

2. Browse history log
   get_history_log

3. Search for specific messages
   search_history_log

4. Advanced operations
   list_sql_services('MESSAGE HANDLING') → validate_query → execute_sql
```

## Files

| File | Purpose |
|------|---------|
| `tools/message-queue.yaml` | 3 curated tool definitions |
| `tools/service-discovery.yaml` | Shared discovery tool |
| `agents/message_queue_agent.py` | Agent + team member |
| `docs/iassist/message-queue.md` | This documentation |

## Usage Examples

```bash
# CLI one-shot
uv run python cli.py --agent message-queue --prompt "Check QSYSOPR for any critical messages."

# Interactive REPL
uv run python cli.py --agent message-queue

# Discovery test
uv run python cli.py --agent message-queue --prompt "What other message handling services are available beyond your built-in tools?"
```

## Factory Repeatability

This agent was built using the iAssist factory pattern. To create the next category agent:

1. Query `SERVICES_INFO WHERE SERVICE_CATEGORY = '{NEXT}'`
2. Curate 5-10 highest-value services → `tools/<slug>.yaml`
3. `uv run python parse_mcp_tools.py`
4. Create `agents/<slug>_agent.py` with curated + `service_discovery` + SQL_TOOLS
5. Register in `app/main.py` + `cli.py`
6. Add tests + docs using the template
