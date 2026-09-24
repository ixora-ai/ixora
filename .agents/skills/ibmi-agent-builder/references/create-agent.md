# Create an agent

Build a new agent in a running workbench. The result is `agents/<slug>.py`, plus `tools/<slug>.yaml` when the agent has named SQL tools, registered in `app/main.py` and exercised through `agno-cli`.

Contents:
- [Scope the agent](#scope-the-agent)
- [Introspect the system](#introspect-the-system)
- [Design and test the SQL tools](#design-and-test-the-sql-tools)
- [Write `tools/<slug>.yaml`](#write-toolsslugyaml)
- [Write `agents/<slug>.py`](#write-agentsslugpy)
- [Register, restart, smoke test](#register-restart-smoke-test)
- [When the smoke test fails](#when-the-smoke-test-fails)

## Scope the agent

You need a purpose (one sentence), a slug, and the target data. Ask only for what the request leaves open. The slug is kebab-case (`orders-reporter`); the files are `agents/orders_reporter.py` and `tools/orders-reporter.yaml`, and the AgentOS id is the slug.

If the user wants ideas, ground them in what IBM i exposes through SQL: an application library's business tables, `QSYS2.AUTHORITY_INFO` and `OBJECT_PRIVILEGES` for security reviews, `QSYS2.ACTIVE_JOB_INFO` and `JOB_QUEUE_INFO` for work management, `QSYS2.SYSTEM_STATUS` and `MEMORY_POOL_INFO` for performance, `QSYS2.OUTPUT_QUEUE_ENTRIES` for spool files.

Leave the model at the workbench default (`app/settings.py`) unless the user asks for another.

## Introspect the system

Use the host `ibmi` CLI to learn the real objects before writing SQL:

```bash
ibmi schemas
ibmi tables ORDERS
ibmi columns ORDERS ORDERHDR
ibmi describe ORDERS.ORDERHDR                  # DDL; add --type VIEW for a view
ibmi related ORDERS ORDERHDR                   # indexes, views, and other dependents
ibmi sql "SELECT COUNT(*) FROM ORDERS.ORDERHDR"
```

For each table the tools will touch, note the real column names and types, keys, row-count magnitude, useful filter columns, and date ranges.

An agent that only needs ad-hoc questions can skip named tools: the toolkit already has `list_schemas`, `list_tables`, `list_columns`, `describe`, `validate_sql`, `validate_and_run_sql`, and `discover_services`. Named tools pay off for the questions users ask repeatedly.

## Design and test the SQL tools

Draft one parameterized statement per capability, with `:param` placeholders and `FETCH FIRST :limit ROWS ONLY` on row-returning queries. Keep each tool specific ("orders for one customer in a date range"); ad-hoc SQL remains the fallback.

Check each statement against the real objects, then check the binding once the YAML exists:

```bash
ibmi validate 'SELECT ORDERNO, ORDERDATE, TOTAL FROM ORDERS.ORDERHDR WHERE CUSTNO = :custno FETCH FIRST :limit ROWS ONLY'
ibmi --tools tools tool orders_for_customer --dry-run --custno 100123 --since 2024-01-01   # resolved SQL and parameters
ibmi --tools tools tool orders_for_customer --custno 100123 --since 2024-01-01             # runs it on the CLI's system
```

Single-quote the SQL in the shell: inside double quotes, a `$` in an IBM i name (`CUST$MST`) is expanded away.

When the design involved choices the user has not seen, show them the tools (name, description, parameters, SQL) before you write the file.

## Write `tools/<slug>.yaml`

`tools/sql-tools-config.schema.json` is the authoritative shape. A working example:

```yaml
tools:
  orders_for_customer:
    source: default          # required by the schema; the connection is the ibmi CLI's system
    description: "Orders placed by one customer since a date, newest first. Use for questions about a specific customer's recent orders."
    statement: |
      SELECT ORDERNO, ORDERDATE, STATUS, TOTAL
      FROM ORDERS.ORDERHDR
      WHERE CUSTNO = :custno AND ORDERDATE >= :since
      ORDER BY ORDERDATE DESC
      FETCH FIRST :limit ROWS ONLY
    parameters:
      - name: custno
        type: string
        required: true
        description: "Customer number"
      - name: since
        type: string
        required: true
        description: "Inclusive start date, YYYY-MM-DD"
        pattern: '^\d{4}-\d{2}-\d{2}$'
      - name: limit
        type: integer
        default: 50
        min: 1
        max: 500
        description: "Maximum rows to return"
    security:
      readOnly: true
    annotations:
      readOnlyHint: true
      idempotentHint: true
```

What the validator catches:

- `parameters` is a list of objects, each with at least `name` and `type`.
- `type` is `string`, `boolean`, `integer`, `float`, or `array`. There is no `number`. An `array` needs `itemType`.
- Numeric bounds are `min` and `max`; string and array lengths are `minLength` and `maxLength`.
- A `default` matches its type (`50`, not `"50"`).
- Every tool needs `source` and `description`.

The validator does not check that each `:param` in `statement` is declared; check that yourself. Keep tools read-only (`security.readOnly: true`): the workbench toolkit runs YAML tools without a confirmation pause.

```bash
./scripts/validate.sh        # or: python scripts/validate_tools.py
```

## Write `agents/<slug>.py`

Copy `agents/ibmi_explorer.py` and adapt the docstring, instructions, id, and name:

```python
"""
Orders Reporter
===============

Answers business questions about the ORDERS library on a live IBM i:
customer orders, statuses, totals. Uses the named tools in
tools/orders-reporter.yaml first and falls back to read-only SQL.
"""

from agno.agent import Agent

from agents.tools.ibmi_cli import IBMiCLITools
from app.settings import default_model
from db import get_postgres_db

INSTRUCTIONS = """\
You answer questions about the ORDERS library on a live IBM i (Db2 for i).

Tools:
- For one customer's recent orders, use the named tool `orders_for_customer`.
  Call `describe_tool` before its first `run_tool` in a session.
  `list_tools(tool_path="tools/orders-reporter.yaml")` lists every named tool.
- For questions no named tool covers, use `validate_and_run_sql` with
  `FETCH FIRST n ROWS ONLY`.
- Confirm table and column names with `list_tables`, `list_columns`, or
  `describe` before writing SQL.

Domain:
- ORDERHDR holds order headers, ORDERDET order lines, CUSTMAST customers.
- You are read-only. Refuse requests to change data.

When a query returns nothing, say so plainly.
"""

orders_reporter = Agent(
    id="orders-reporter",
    name="OrdersReporter",
    model=default_model(),
    db=get_postgres_db(),
    tools=[IBMiCLITools()],
    instructions=INSTRUCTIONS,
    enable_agentic_memory=True,
    add_datetime_to_context=True,
    add_history_to_context=True,
    num_history_runs=5,
    markdown=True,
)
```

Notes:
- No `if __name__ == "__main__":` block; AgentOS owns the lifecycle.
- `IBMiCLITools()` is unscoped: the agent can describe and run any tool in `tools/`. `toolsets=[...]` scoping needs entries in `tools/toolsets.json`, which ships empty.
- `validate_and_run_sql` validates before it runs, so instructions need not ask for a separate `validate_sql` call.
- Knowledge, memory changes, schedules, or extra toolkits belong in [extend-agent.md](extend-agent.md) once the SQL version works.

## Register, restart, smoke test

1. In `app/main.py`, import the agent and add it to `agents=[...]`.
2. In `app/agentos.yaml`, add two or three `chat.quick_prompts` for the agent id, drafted from its instructions:

   ```yaml
   chat:
     quick_prompts:
       orders-reporter:
         - "Show me customer 100123's orders since 2024-01-01"
         - "Which 10 customers have the highest order totals this year?"
   ```

3. Restart and confirm it registered:

   ```bash
   docker compose restart agentos-api
   until curl -sSf http://localhost:8000/health >/dev/null 2>&1; do sleep 2; done
   agno-cli agent list --json id,name
   ```

4. Run a quick prompt, resume any confirmation pause, and read the trace:

   ```bash
   agno-cli agent run orders-reporter "Show me customer 100123's orders since 2024-01-01"
   agno-cli agent continue orders-reporter <run_id> --confirm      # only if the run paused
   agno-cli trace list --agent-id orders-reporter --limit 3
   agno-cli trace get <trace_id>
   ```

The agent works when the answer is grounded in real rows and the trace shows the named tool (`describe_tool`, then `run_tool`) where one fits.

## When the smoke test fails

| Symptom | Likely cause and fix |
|---|---|
| Slug missing from `agent list` | Import error or typo in `agents=[...]`: `docker compose logs agentos-api --since 2m` |
| Answers without the named tool when one fits | Instructions too weak: name the tool and the question it answers. If it persists, run [improve-agent.md](improve-agent.md) |
| `run_tool` connection error | The container's `ibmi` system: `docker compose exec agentos-api ibmi system list`, and `IBMI_SYSTEM` in `.env` |
| HTTP 5xx | Traceback in `docker compose logs agentos-api --since 2m` |

## Hand off

Give the user the slug, the files you wrote, and the quick prompts. Suggest [improve-agent.md](improve-agent.md) to harden the agent or [extend-agent.md](extend-agent.md) to add a capability.
