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
stable shape and Python callers can either index fields (`env["ok"]`) or read
typed accessors (`env.ok`, `env.error_code`).

## Architecture at a glance

```
                      ┌────────────────────────────────────────────┐
   agent method call  │ IBMiToolkit (toolkit.py)                    │
   ─────────────────► │  validate → resolve scope → delegate/dispatch│
                      └───┬───────────────┬──────────────┬──────────┘
              preflight   │      scope     │   discovery  │   dispatch
            (validators)  │  (Scope tuple) │ (toolsets.json)│ (MCP call)
                          ▼               ▼              ▼          ▼
                    PreflightError    resolve_scope   list/describe  parse_mcp_result
                          │               │          (no network)   error_envelope_*
                          └───────────────┴──────────────┴──────────┘
                                          ▼
                                  Envelope (canonical JSON)
```

Each method is thin: it **validates** its inputs (preflight), **resolves the
per-call scope**, then either **delegates** to local discovery (no network) or
**dispatches** one MCP call and normalizes the result. All four collaborators
return — or are folded into — an `Envelope`.

## Package layout

One concern per submodule:

| Module | Responsibility |
|---|---|
| [`envelope.py`](./envelope.py) | `Envelope` (dict + typed accessors), `Source` enum, error codes, `PreflightError`, factories |
| [`sql.py`](./sql.py) | Pure SQL builders — literal escaping, `QCMDEXC` wrapper, `SERVICES_INFO` query |
| [`preflight.py`](./preflight.py) | Pure validators / coercers returning `PreflightError \| None` (or a value) |
| [`responses.py`](./responses.py) | Pydantic models for the server's `structuredContent` payloads (the part that varies by server version) |
| [`dispatch.py`](./dispatch.py) | `CallToolResult` / exception → `Envelope` mapping |
| [`scope.py`](./scope.py) | Per-call tool-scope resolution (`Scope`) |
| [`discovery.py`](./discovery.py) | Local list/describe from `toolsets.json` — **never touches MCP** |
| [`toolkit.py`](./toolkit.py) | `IBMiToolkit` — Agno wiring, the describe→run gate, MCP dispatch chokepoint, thin methods |

## Design principles (what was built, and why)

The toolkit is **behavior-stable but type-first**. A few deliberate choices keep
the source small and the wire contract fixed:

1. **Typed reads, dict writes.** `Envelope` stays a `dict` subclass (the wire
   format *is* a dict, serialized once in `__str__`), but exposes read-only
   accessors (`.ok`, `.data`, `.error_code`, `.elapsed_ms`) so branching logic
   reads attributes instead of poking string keys. The LLM-facing JSON is
   byte-for-byte unchanged.
2. **Closed vocabularies are enums.** `ixora.source` is a `Source` `StrEnum`
   (`preflight` / `mcp` / `runtime` / `python`). A `StrEnum` member *is* its
   string, so it serializes and compares exactly like the old bare strings while
   the call sites stay typed.
3. **The per-call scope is a value, not a 4-tuple.** `resolve_scope(...)` returns
   a `Scope` `NamedTuple` — callers read `scope.toolsets` / `scope.allowed`, and
   `Scope.search_space(...)` centralizes the "search my toolsets, or all of them
   if unrestricted" rule that used to be copy-pasted at every discovery site.
4. **One dispatch chokepoint, one parse seam.** Every server call flows through
   `_dispatch` → `_invoke` → `parse_mcp_result`. The MCP payload shape lives in
   one place (`responses.MCPToolPayload`); the overloaded `-32602` ("not
   registered" vs. "bad argument") is disambiguated by one rule
   (`dispatch._is_tool_not_found`).
5. **Discovery is offline and separate.** `list_tools` / `describe_tool` /
   `list_toolsets` read `toolsets.json` only — they never need the server — so
   that logic lives in `discovery.py`, leaving `toolkit.py` focused on the Agno
   contract and the MCP wire.
6. **Validation returns values, not exceptions.** `preflight.py` functions
   return `PreflightError | None` (or a parsed value); the call site converts a
   non-`None` error into an `Envelope`. No control flow by exception inside the
   toolkit.

## Envelope shape

Every tool — successful or failed — returns the same nested shape:

```json
{
  "ok": false,
  "command": "run_cl",
  "error": {"code": "PREFLIGHT_READ_ONLY_VIOLATION", "message": "...", "details": {}},
  "ixora": {"tool": "run_cl", "elapsed_ms": 12.34, "source": "preflight"}
}
```

`ixora.source` (a `Source` member) is one of:

- `preflight` — Python-side validation rejected the call before it left the toolkit
- `mcp` — the MCP server executed the tool (success or a domain failure it reported)
- `runtime` — the MCP call itself never produced a usable result (unreachable, timeout, unparseable)
- `python` — synthetic success built inside the toolkit (e.g. `list_tools`, `describe_tool`)

Error-code prefixes let the LLM branch without string-matching:

- `PREFLIGHT_*` — Python-side mistake (bad args, out-of-scope tool, missing `describe_tool`)
- `RUNTIME_*` — the MCP call failed (`RUNTIME_MCP_UNREACHABLE` / `RUNTIME_MCP_TIMEOUT` / `RUNTIME_MCP_TOOL_NOT_FOUND`)
- `ENVELOPE_*` — the server replied in a malformed shape
- *(unprefixed)* — server-origin codes (`SQL_ERROR`, `-32010`, ...) pass through unchanged

## Exposed tools

Constructed via `IBMiToolkit(toolsets=[...], url=...)`. All tools register as Agno
functions; `validate_and_run_sql` and `run_cl` additionally require user
confirmation (HITL). Each toolkit method maps to one server tool (or, for
discovery, to a local read of `toolsets.json`):

| Toolkit method | Backed by |
|---|---|
| `validate_and_run_sql(statement)` | `validate_query` → then `execute_sql` (skips execute if validation fails) |
| `validate_sql(statement)` | `validate_query` |
| `run_cl(command, read_only=True)` | `execute_sql(QSYS2.QCMDEXC(...))`; read-only enforces the inquiry-verb allowlist (`DSP`/`RTV`/`PRT`/`CHK`) client-side |
| `list_schemas(filter_pattern="")` | `list_schemas` (`include_system=true` to keep `Q*`/`SYS*` visible) |
| `list_tables(schema)` | `list_tables_in_schema` |
| `list_columns(schema, table)` | `get_table_columns` |
| `list_related(schema, table, object_type="")` | `get_related_objects` (`SYSTOOLS.RELATED_OBJECTS`; optional type filter) |
| `describe(object_name, object_type="TABLE")` | `describe_sql_object` (splits `SCHEMA.OBJECT`) |
| `discover_services(service_name_filter="")` | `execute_sql(QSYS2.SERVICES_INFO ...)` |
| `list_tools(...)` | **local** — reads `toolsets.json` + per-agent YAML (no MCP) |
| `describe_tool(tool_name)` | **local** — reads the tool's schema from `toolsets.json` (no MCP) |
| `run_tool(tool_name, parameters="")` | `tools/call(tool_name, params)` (requires prior `describe_tool`) |

`run_sql(statement)` exists on the class (→ `execute_sql`) but is **not**
registered — the LLM-facing SQL entry is `validate_and_run_sql`.

### The list → describe → run workflow

`run_tool` is gated by a pre-hook (`_require_schema_disclosed`): for any given
`tool_name`, the agent MUST call `describe_tool(tool_name)` first in the same
session. If it doesn't, Agno converts the `AgentRunException` into a recoverable
tool failure (`PREFLIGHT_SCHEMA_NOT_DISCLOSED`) so the model self-corrects:

```
list_tools()
  → describe_tool("active_job_info")
  → run_tool("active_job_info", {"limit": 10})
```

Discovery (`list_tools` / `describe_tool`) is **local** — it reads
`tools/toolsets.json` (plus per-agent YAML) and never needs the MCP server. Only
execution (`run_tool`) and the SQL/CL methods hit the server. Successful
`describe_tool` calls record the tool name in
`run_context.session_state["ibmi_described"]`, which the pre-hook inspects.

## Curating the tool surface

Scope comes from one of two places, in precedence order
(`scope.resolve_scope`):

1. **`run_context.dependencies`** (builder-registered / DB-backed agents): the
   runtime dict carries `ibmi_toolsets`, `ibmi_extra_tools`, and
   `ibmi_extra_inventory`, populated from the component's persisted
   `config.dependencies`. Agno deep-copies it fresh per run, so mutations don't
   leak across runs. This **overrides** the instance defaults whenever any of
   the three keys is present.
2. **`toolsets=[...]` at `__init__`** (static agents): a curated list resolved
   at construction time.

`run_tool`, `describe_tool`, and the scope path of `list_tools()` enforce the
same allowlist (`preflight.require_toolset_scope`): names inside the resolved
toolsets **or** in the extras list pass; anything else is rejected with
`PREFLIGHT_TOOL_NOT_IN_SCOPE`. A tool in scope per `toolsets.json` but not
registered on the live server fails with `RUNTIME_MCP_TOOL_NOT_FOUND`.

```python
# Static agent — construction-time toolset scope
IBMiToolkit(toolsets=["performance", "daily_health"])

# Shared singleton (registry) — no scope at __init__; scope comes per-call
# from run_context.dependencies
IBMiToolkit()
```

A `Scope` with `scoped=True` and an empty `allowed` set **denies every tool**
(fail closed); an unrestricted agent (`scoped=False`) searches and allows every
tool.

## Security invariants

Enforced structurally, not by convention:

1. **No f-string SQL.** All SQL literals flow through `_escape_sql_literal` in
   [`sql.py`](./sql.py), which doubles single quotes per Db2 rules.
2. **Read-only CL by default.** `run_cl(..., read_only=True)` checks the CL verb
   against `{DSP, RTV, PRT, CHK}` and rejects control characters before dispatch.
   The server's `execute_sql` read-only check is purely syntactic, so this
   client-side gate is the real guard on QCMDEXC.
3. **Read-only SQL floor (mapepire backend).** Every IBM i job is opened with
   the JDBC properties in `DB2i_JDBC_OPTIONS` (default `access=read call`:
   SELECT plus stored-procedure CALL, no direct INSERT/UPDATE/DELETE), so the
   driver itself refuses writes (JT400 answers `SQLSTATE 42505`, SQLCODE
   `-99999`, "Connection authorization failure occurred"; verified live).
   Ahead of that, `require_read_only_sql` in
   [`preflight.py`](./preflight.py) fails fast on anything whose first token is
   not `SELECT`/`WITH`/`VALUES`, on a second `;`-separated statement, and on
   statements over 10 000 characters; `validate_and_run_sql` additionally
   rejects a parsed `SQL_STATEMENT_TYPE` other than `QUERY`. `run_tool` applies
   the lexical gate to the bound YAML statement, so an agent's inline YAML
   cannot smuggle a write. Setting `DB2i_JDBC_OPTIONS=access=all` opens the job
   for writes and switches both statement gates off; HITL confirmation on
   `validate_and_run_sql` / `run_cl` is then the only brake. Note that Agno
   collects the confirmation *before* the method runs, so a rejected write is
   reported after the user approved it.
4. **Small agent surface.** Only the toolkit's own methods are registered — the
   raw mutating server tools (`execute_sql`, `execute_cl_command`, …) are never
   agent-visible, so HITL is enforced at exactly the method the model calls.
   `run_tool` additionally refuses any tool with `readOnlyHint=false` (it has no
   confirmation gate).
5. **Scope curation.** The scope gate is resolved per run; the LLM cannot widen
   its own scope at call time.
6. **Structured logs.** Every dispatch emits one `ibmi.invoke` log line with
   tool name, MCP tool, param count, elapsed time, and error code — **never**
   raw SQL or parameters.

## Dispatch pipeline

`toolkit.py:_dispatch()` is the single chokepoint for every server call:

```
method(args)
  → _dispatch(server_tool, params)
  → _invoke: get_session_for_run() → session.call_tool(server_tool, params)
       (re-establishes a stale/missing session in this task and retries once)
  → parse_mcp_result(CallToolResult) → Envelope   (source: "mcp")
       | on exception → error_envelope_from_exception(...)   (source: "runtime")
  → structured log line
  → return Envelope
```

A call is treated as failed when **any** of: `isError is True`,
`structuredContent.success is False`, or the call raised a JSON-RPC error.
Missing `isError` means *not an error* (it defaults to `False`).

> **Shared-instance note.** The registry registers a single
> `IBMiToolkit(backend="cli", name="ibmi-cli")` that backs every DB-rehydrated
> (builder-created) agent. The name is deliberately **not** `ibmi`: AgentOS
> discovers the static agents' MCP-backed instances into the same registry under
> that name, and Agno binds a stored tool by `(toolkit, name)`, so a shared name
> would make the binding last-write-wins. Because the registry instance is not in
> those agents' `tools` list, Agno never `connect()`s it, and an MCP session
> opened in one request's task is invalid in the next. `_invoke` handles this by
> re-establishing the session in the current task and retrying once.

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
