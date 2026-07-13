# Create a new IBM i agent

Build a new agent in the workbench. **The output is one Python file —
`agents/<slug>.py`** — plus `tools/<slug>.yaml` (its SQL tools, validated
against the IBM i MCP server's schema). You introspect the target system,
design and validate the tools, write the agent, register it, restart, and
smoke-test it via `agno-cli`. Typical timeline: 10–20 minutes.

This is the IBM-i adaptation of the AgentOS railway template's
`create-new-agent` prompt — it carries the same shape, plus the agent-builder
discipline of introspect → draft SQL → validate → preview → emit YAML.

## Step 0 — Preconditions

- A workbench is scaffolded and running. If not, do `reference/init.md` first.
  Quick check: `curl -sSf http://localhost:8000/health` and `test -f app/main.py`.
- `agno-cli` context points at the workbench: `agno-cli config show`.
- The `ibmi` CLI is configured locally: `ibmi schemas` returns libraries.
  You'll use it on *this* machine to introspect the system while designing.
- Recommend a feature branch: `git checkout -b agent/<slug>-$(date +%Y%m%d)`
  (if the workbench folder is a git repo).

## Step 1 — Decide what to build

Ask the user with the `AskUserQuestion` tool. First branch:

> "Do you have a specific agent in mind, or want a guided pick?"

If guided, ask their role / what IBM i work is repetitive for them, then
surface 3–5 concrete ideas grounded in real IBM i capabilities, e.g.:

- a **library reporting agent** — answers business questions over the tables
  in one application library (orders, inventory, customers, …)
- a **security review agent** — user profiles with `*ALLOBJ`, special
  authorities, public authority on sensitive objects (`QSYS2.AUTHORITY_INFO`,
  `OBJECT_PRIVILEGES`)
- a **work-management agent** — active jobs by subsystem/user, long-running
  SQL, job queues (`QSYS2.ACTIVE_JOB_INFO`, `JOB_INFO`, `JOB_QUEUE_INFO`)
- a **performance triage agent** — system status, memory pools, disk, temp
  storage (`QSYS2.SYSTEM_STATUS`, `MEMORY_POOL_INFO`, `SYSTMPSTG`)
- a **spool/output agent** — output queue entries, old spooled files
  (`QSYS2.OUTPUT_QUEUE_ENTRIES`)

Once they pick, gather the **specifics** (ask only what you don't know):

1. **Name + purpose** — one sentence ("Answers business questions about the
   ORDERS application library").
2. **Slug** — short kebab-case id, e.g. `orders-reporter`. The file will be
   `agents/orders_reporter.py`; the tools file `tools/orders-reporter.yaml`;
   the AgentOS id `orders-reporter`.
3. **Target data** — which library/libraries and which kinds of question. This
   drives Step 2.
4. **Model** — defaults to the workbench default (`anthropic:claude-sonnet-4-6`
   via `app.settings.default_model()`). Only override if the user asks.

## Step 2 — Introspect the target system

Use the **`ibmi` CLI** (not the workbench) to build a concrete picture before
writing anything. (See the `ibmi` CLI skill for the full command surface.)

```bash
ibmi schemas                                  # libraries
ibmi tables ORDERS                            # tables/views in a library
ibmi describe ORDERS.ORDERHDR                 # DDL: columns, keys, types
ibmi describe ORDERS.ORDERHDR --type VIEW     # for views
ibmi sql "SELECT COUNT(*) FROM ORDERS.ORDERHDR FETCH FIRST 1 ROWS ONLY"   # row counts, ranges
```

Note for each table you'll build tools against: real column names + types,
primary/foreign keys, row count order of magnitude, useful filter columns,
date ranges. Don't guess names — confirm with `describe`.

If the agent doesn't need custom SQL tools at all (it just needs ad-hoc
querying / introspection), you can skip Steps 3–4 — the built-in
`IBMiCLITools` tools (`list_schemas`, `list_tables`, `list_columns`,
`describe`, `validate_sql`, `validate_and_run_sql`, `discover_services`) cover
it. Most useful agents *do* want a few named tools, though — proceed.

## Step 3 — Design the SQL tools

For each capability the agent needs, draft a **parameterized** SQL statement:

- Use `:param_name` placeholders. Db2 for i: `FETCH FIRST :limit ROWS ONLY`
  (never `LIMIT`); uppercase unquoted identifiers; `UPPER(:x)` for
  case-insensitive matches.
- Keep tools **specific and well-scoped** — prefer "orders for a customer in a
  date range" over "run any SELECT". The agent always has ad-hoc SQL as a
  fallback; named tools are for the common, well-shaped questions.
- **Validate every statement** before finalizing:
  ```bash
  ibmi sql --validate "SELECT ORDERNO, ORDERDATE, TOTAL
                       FROM ORDERS.ORDERHDR
                       WHERE CUSTNO = :custno AND ORDERDATE >= :since
                       ORDER BY ORDERDATE DESC
                       FETCH FIRST :limit ROWS ONLY"
  ```
  Fix syntax errors against the real DDL from Step 2.

Then **preview to the user** before writing the YAML — show every tool:

| Tool | Description | Parameters | SQL |
|---|---|---|---|
| `orders_for_customer` | Orders for one customer since a date | `:custno` (string, req), `:since` (string, req), `:limit` (int, default 50) | `SELECT … FETCH FIRST :limit ROWS ONLY` |

Wait for explicit "yes, build these" (or apply their edits) before Step 4.

## Step 4 — Author and validate `tools/<slug>.yaml`

Write the file against the schema at **`tools/sql-tools-config.schema.json`**
(read it if unsure — it's the authoritative reference). Shape:

```yaml
# tools/orders-reporter.yaml
sources:
  default:
    host: ${DB2i_HOST}
    user: ${DB2i_USER}
    password: ${DB2i_PASS}
    port: 8076
    ignore-unauthorized: true

tools:
  orders_for_customer:
    source: default
    description: "Orders placed by a given customer since a date, newest first. Use when asked about a specific customer's recent orders."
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
        description: "Inclusive start date, ISO format (YYYY-MM-DD)"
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

Schema gotchas the validator catches (and the IBM i MCP server enforces):

- `parameters` is a **list of objects**, each with at least `name` and `type`.
- `type` is one of `string | boolean | integer | float | array` — **no
  `number`**; use `float` or `integer`.
- Numeric bounds are `min` / `max` (numbers). String/array length bounds are
  `minLength` / `maxLength`. `enum` is a list. `pattern` is a regex string.
- `array`-typed parameters need an `itemType` (`string | boolean | integer |
  float`).
- A `default` must match the declared `type` (integer default is `50`, not
  `"50"`).
- Every tool needs `source` and `description` (those are the only required
  keys); reference a source defined in the top-level `sources:` block.
- `:param` names in `statement` must match declared `parameters`.
- Use `security.readOnly: true` for SELECT-only tools. Don't author tools that
  modify data — this workbench's agents are read-oriented.

Validate:

```bash
python scripts/validate_tools.py        # or: ./scripts/validate.sh
```

If it reports errors, read them carefully, re-author against the schema, and
re-run until clean.

## Step 5 — Write `agents/<slug>.py`

Start from the reference agent `agents/ibmi_explorer.py` and adapt. Required
shape:

```python
"""
Orders Reporter Agent
=====================

Answers business questions about the ORDERS application library on a live
IBM i system: customer orders, statuses, totals. Uses named SQL tools
(tools/orders-reporter.yaml) first; falls back to ad-hoc read-only SQL.
"""

from agno.agent import Agent

from agents.tools.ibmi_cli import IBMiCLITools
from app.settings import default_model
from db import get_postgres_db

INSTRUCTIONS = """\
You are an ORDERS reporting agent for a live IBM i (Db2 for i) system.

Tool policy:
1. Prefer a named YAML tool when one fits the question. Call `list_tools`,
   then `describe_tool(<name>)`, then `run_tool(<name>, {...})`.
2. Fall back to `validate_and_run_sql` for one-off questions no named tool
   covers. Always `validate_sql` first; always add `FETCH FIRST n ROWS ONLY`.
3. Use `list_tables` / `list_columns` / `describe` to confirm names before
   writing SQL — never guess column or table names.

Domain:
- The ORDERS library holds order headers (ORDERHDR) and lines (ORDERDET);
  customers in CUSTMAST. Identifiers are uppercase.
- This system is read-only to you. Refuse any request to modify data.

When a query returns nothing or you can't find an object, say so plainly.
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

- No `if __name__ == "__main__":` block — AgentOS owns the lifecycle.
- `IBMiCLITools()` with no `toolsets=` arg gives the agent all the built-in
  IBM i tools plus `run_tool`/`describe_tool`/`list_tools` over whatever YAML
  tools are in `tools/` — including the one you just wrote. (Construction-time
  `toolsets=[…]` scoping needs entries in `tools/toolsets.json`, which the
  workbench ships empty; per-agent YAML tools are the workbench way.)
- Keep `INSTRUCTIONS` tight. The "prefer named tools first, ad-hoc SQL as
  fallback, never guess names, read-only" rules are the load-bearing ones.
- If the user wants the agent to need an extra capability (knowledge base,
  scheduled task, web search), that's `reference/extend-agent.md` territory —
  ship the SQL-tools version first, then extend.

## Step 6 — Register it

In `app/main.py`: add `from agents.orders_reporter import orders_reporter`
near the other agent imports, and append `orders_reporter` to the
`agents=[...]` list.

In `app/config.yaml`: add a `chat.quick_prompts` block keyed by the agent id
with three prompts that exercise it — these become the "sections" surface in
the chat UI. Draft them from the agent's `INSTRUCTIONS` (the user can refine):

```yaml
  quick_prompts:
    orders-reporter:
      - "Show me customer 100123's orders since 2024-01-01"
      - "Which 10 customers have the highest order totals this year?"
      - "What's the status breakdown of orders placed last month?"
```

## Step 7 — Restart and verify

```bash
docker compose restart agentos-api          # or: podman compose restart agentos-api
until curl -sSf http://localhost:8000/health >/dev/null 2>&1; do sleep 1; done
agno-cli agent list --json id,name | grep <slug>
```

If the slug isn't there: the import failed or the container didn't restart —
`docker compose logs agentos-api --since 2m` (look for import errors / typos in
`agents=[...]`).

## Step 8 — Smoke test

Run one of the quick prompts from Step 6 via `agno-cli`:

```bash
agno-cli agent run <slug> "<one of the quick_prompts>"
```

The first SQL-touching run pauses for approval:

```bash
agno-cli approval list
agno-cli approval resolve <approval_id> --approve     # see `agno-cli approval --help` for exact flags
```

Then inspect the trace to confirm the *right* tools fired (a named YAML tool
when one fit, not just raw SQL):

```bash
agno-cli trace list --agent-id <slug> --limit 3
agno-cli trace get <trace_id>          # span tree: run_tool / validate_and_run_sql / ...
```

Pass = HTTP 200, non-empty answer grounded in real data, and the expected
tool spans in the trace.

## Step 9 — If the smoke test fails

- **Agent answers but never calls a YAML tool** when one obviously fit →
  instructions too weak. Tighten the tool policy ("for questions about a
  specific customer's orders, use the `orders_for_customer` tool"). Re-run.
  If it keeps ignoring the tool, run `reference/improve-agent.md` for a proper
  probe loop.
- **`run_tool` fails with a connection error** → the container's `ibmi` can't
  reach IBM i for YAML tools. Check `DB2i_HOST` / `DB2i_USER` / `DB2i_PASS`
  are set in `.env` and the source name in the YAML matches the `sources:`
  block. Restart after editing `.env`.
- **`PREFLIGHT_SCHEMA_NOT_DISCLOSED`** in a trace → that's the toolkit's
  list→describe→run gate working as designed; the agent will self-correct by
  calling `describe_tool` first. If it loops, the instructions don't mention
  the `list_tools → describe_tool → run_tool` order — add it.
- **HTTP 5xx** → `docker compose logs agentos-api --since 2m` for the
  traceback (missing env var, import typo, bad `tools=`).
- **Tool YAML rejected by `validate_tools.py`** → re-read the schema section in
  Step 4; the message names the failing path.

## Step 10 — Hand off

Tell the user the agent's slug, the two files produced (`agents/<slug>.py`,
`tools/<slug>.yaml`), and the quick prompts. Suggest next steps:
`reference/improve-agent.md` (autonomous hardening) or
`reference/extend-agent.md` (add a capability). Suggested commit:
`feat(<slug>): add IBM i agent + SQL tools`.
