# ibmi — IBM i Toolkit (MCP-backed)

Agno toolkit that exposes a **small, fixed progressive-disclosure surface** over
IBM i and runs every tool through the **`ibmi-mcp-server`** (`tools/call`). It is
the bridge between an Agno agent and a live IBM i system: database introspection,
SQL execution, CL command dispatch (via `QSYS2.QCMDEXC`), and YAML-defined tool
discovery/execution.

`IBMiToolkit` subclasses `agno.tools.mcp.MCPTools` so Agno drives its connection
lifecycle, but it registers **only its own ~11 methods** as agent functions —
never the server's raw tools. That keeps the agent's tool surface small and
stable no matter how many toolsets the server hosts (the whole point of
progressive disclosure).

Every tool returns an **`Envelope`** — a `dict[str, Any]` subclass that
stringifies to canonical JSON at the Agno wire boundary, so the LLM sees a
stable shape and Python callers can index fields directly (`env["ok"]`,
`env["data"]`).

## Package Layout

One concern per submodule:

| Module | Responsibility |
|---|---|
| [`envelope.py`](./envelope.py) | `Envelope` type, `PreflightError`, error codes, failure-envelope factories (§B) |
| [`sql.py`](./sql.py) | Pure SQL builders — literal escaping, `QCMDEXC` wrapper, `SERVICES_INFO` query (§C) |
| [`preflight.py`](./preflight.py) | Pure validators returning `PreflightError \| None` (§D) |
| [`dispatch.py`](./dispatch.py) | MCP `CallToolResult` → `Envelope` parser (§E) |
| [`toolkit.py`](./toolkit.py) | `IBMiToolkit` — the public Agno toolkit class (§F + §G) |

## Envelope Shape

Every tool — successful or failed — returns the same nested shape:

```json
{
  "ok": false,
  "command": "run_cl",
  "error": {"code": "PREFLIGHT_READ_ONLY_VIOLATION", "message": "...", "details": {}},
  "ixora": {"tool": "run_cl", "elapsed_ms": 12.34, "source": "preflight"}
}
```

`ixora.source` is one of:

- `preflight` — Python-side validation rejected the call before it left the toolkit
- `mcp` — the MCP server executed the tool (success or a domain failure it reported)
- `runtime` — the MCP call itself never produced a usable result (unreachable, timeout, unparseable)
- `python` — synthetic success envelope built inside the toolkit (e.g. `list_tools`, `describe_tool`)

Error-code prefixes let the LLM branch without string-matching:

- `PREFLIGHT_*` — Python-side mistake (bad args, out-of-scope tool, missing `describe_tool`)
- `RUNTIME_*` — the MCP call failed (`RUNTIME_MCP_UNREACHABLE` / `RUNTIME_MCP_TIMEOUT` / `RUNTIME_MCP_TOOL_NOT_FOUND`)
- `ENVELOPE_*` — the server replied in a malformed shape
- *(unprefixed)* — server-origin codes (`SQL_ERROR`, `-32010`, ...) pass through unchanged

## Exposed Tools

Constructed via `IBMiToolkit(toolsets=[...], url=...)`.
All tools are registered as Agno functions; `validate_and_run_sql` and `run_cl`
additionally require user confirmation (HITL). Each toolkit method maps to one
server tool (or, for discovery, to a local read of `toolsets.json`):

| Toolkit method | Backed by |
|---|---|
| `validate_and_run_sql(statement)` | `validate_query` → then `execute_sql` (skips execute if validation fails) |
| `validate_sql(statement)` | `validate_query` |
| `run_cl(command, read_only=True)` | `execute_sql(QSYS2.QCMDEXC(...))`; read-only enforces the inquiry-verb allowlist (`DSP`/`RTV`/`PRT`/`CHK`) client-side |
| `list_schemas(filter_pattern="")` | `list_schemas` (`include_system=true` to keep `Q*`/`SYS*` visible) |
| `list_tables(schema)` | `list_tables_in_schema` |
| `list_columns(schema, table)` | `get_table_columns` |
| `describe(object_name, object_type="TABLE")` | `describe_sql_object` (splits `SCHEMA.OBJECT`) |
| `discover_services(service_name_filter="")` | `execute_sql(QSYS2.SERVICES_INFO ...)` |
| `list_tools(...)` | **local** — reads `toolsets.json` + per-agent YAML (no MCP) |
| `describe_tool(tool_name)` | **local** — reads the tool's schema from `toolsets.json` (no MCP) |
| `run_tool(tool_name, parameters="")` | `tools/call(tool_name, params)` (requires prior `describe_tool`) |

`run_sql(statement)` exists on the class (→ `execute_sql`) but is **not**
registered — the LLM-facing SQL entry is `validate_and_run_sql`.

### The list → describe → run workflow

`run_tool` is gated by a pre-hook: for any given `tool_name`, the agent MUST
call `describe_tool(tool_name)` first in the same session. If it doesn't, Agno
converts the `AgentRunException` into a recoverable tool failure
(`PREFLIGHT_SCHEMA_NOT_DISCLOSED`) so the model self-corrects:

```
list_tools()
  → describe_tool("system_status")
  → run_tool("system_status", '{"limit": 10}')
```

Discovery (`list_tools` / `describe_tool`) is **local** — it reads
`tools/toolsets.json` (plus per-agent YAML) and never needs the MCP server. Only
execution (`run_tool`) and the SQL/CL methods hit the server. Successful
`describe_tool` calls record the tool name in
`run_context.session_state["ibmi_described"]`, which the pre-hook inspects.
(The raw SQL `statement` of a YAML tool is no longer surfaced by `describe_tool`
— the gate keys off the tool *name*, not its SQL.)

## Curating the tool surface

Scope comes from one of two places, in this precedence order:

1. **`run_context.dependencies`** (builder-registered / DB-backed agents): the
   runtime dict carries `ibmi_toolsets`, `ibmi_extra_tools`, and
   `ibmi_extra_inventory` keys, populated from the component's persisted
   `config.dependencies`. Agno deep-copies it fresh per run, so mutations don't
   leak across runs. This **overrides** the instance defaults whenever any of
   the three keys is present.
2. **`toolsets=[...]` at `__init__`** (static agents): a curated list resolved
   at construction time.

`run_tool`, `describe_tool`, and the scope path of `list_tools()` enforce the
same allowlist: names inside the resolved toolsets **or** in the extras list
pass; anything else is rejected with `PREFLIGHT_TOOL_NOT_IN_SCOPE`. A tool that
is in scope per `toolsets.json` but not registered on the live MCP server fails
with `RUNTIME_MCP_TOOL_NOT_FOUND`.

```python
# Static agent — construction-time toolset scope
IBMiToolkit(toolsets=["performance", "daily_health"])

# Shared singleton (registry) — no scope at __init__; scope comes per-call
# from run_context.dependencies
IBMiToolkit()
```

## Security Invariants

These rules are enforced structurally, not by convention:

1. **No f-string SQL.** All SQL literals flow through `_escape_sql_literal` in
   [`sql.py`](./sql.py), which doubles single quotes per Db2 rules.
2. **Read-only CL by default.** `run_cl(..., read_only=True)` checks the CL verb
   against `{DSP, RTV, PRT, CHK}` before dispatch
   (`PREFLIGHT_READ_ONLY_VIOLATION`). The server's `execute_sql` read-only check
   is purely syntactic, so this client-side gate is the real guard on QCMDEXC.
3. **Small agent surface.** Only the toolkit's own methods are registered — the
   raw mutating server tools (`execute_sql`, `execute_cl_command`, …) are never
   agent-visible, so HITL is enforced at exactly the method the model calls.
4. **Scope curation.** The scope gate used by `run_tool`/`describe_tool` is
   resolved per run from the toolsets/extras above; the LLM cannot widen its own
   scope at call time.
5. **Structured logs.** Every dispatch emits one `ibmi.invoke` log line with
   tool name, MCP tool, param count, elapsed time, and error code — **never**
   raw SQL or parameters.

## Dispatch Pipeline

`toolkit.py:_dispatch()` is the single chokepoint for every server call:

```
method(args)
  → _dispatch(server_tool, params)
  → _invoke: get_session_for_run() → session.call_tool(server_tool, params)
       (re-establishes a stale/missing session in this task and retries once)
  → _parse_mcp_result(CallToolResult) → Envelope   (source: "mcp")
  → structured log line
  → return Envelope
```

A call is treated as failed when **any** of: `isError is True`,
`structuredContent.success is False`, or the call raised a JSON-RPC error.
Missing `isError` means *not an error* (it defaults to `False`).

> **Shared-instance note.** The registry registers a single `IBMiToolkit()` that
> backs every DB-rehydrated agent. Because that instance is not in those agents'
> `tools` list, Agno never `connect()`s it, and an MCP session opened in one
> request's task is invalid in the next. `_invoke` handles this by
> re-establishing the session in the current task and retrying once. (Static and
> module-level agents that own their toolkit are connected by Agno normally.)

## Construction

```python
from agents.tools.ibmi import IBMiToolkit

tools = IBMiToolkit(
    toolsets=["performance"],   # scope via named toolsets (static agents)
    url="http://ibmi-mcp-server:3010/mcp",  # defaults to settings.mcp.url
)
```

`url` defaults to `settings.mcp.url` (the Docker-internal `ibmi-mcp-server:3010`;
`cli.py` overrides it to `localhost:3010` for local agent loops). In `ibmi` auth
mode the toolkit wires a per-request `header_provider` so each run gets its own
authenticated session.

## Related

- [`docs/agent-builder.md`](../../../docs/agent-builder.md) — agent builder, IBM i toolkit, YAML tools
- [`tools/*.yaml`](../../../tools/) — YAML tool definitions consumed by `run_tool` / `describe_tool`
