# ibmi — IBM i Toolkit (in-process Mapepire)

Agno toolkit that exposes a **small, fixed progressive-disclosure surface** over
IBM i and runs every tool **inside the API process** over the Mapepire WebSocket
protocol (`mapepire/`, port 8076 on the IBM i). It is the bridge between an Agno
agent and a live IBM i system: database introspection, SQL execution, CL command
dispatch (via `QSYS2.QCMDEXC`), and YAML-defined tool discovery/execution. There
is no MCP server and no CLI subprocess in the path.

`IBMiToolkit` subclasses `agno.tools.Toolkit` and registers **only its own ~13
methods** as agent functions. That keeps the agent's tool surface small and
stable no matter how many YAML toolsets exist (the whole point of progressive
disclosure). There is no connection to open: pools are created lazily on the
first call and owned by the process.

Every call runs as the **connection bound to the calling agent's profile slot**,
or, when no binding fills it, the run's caller's default connection if the agent
is theirs or code-defined (`runtime.resolve.resolve_target`, see
`docs/agent-runtime/`). Each method takes
the framework-injected `agent` (and `team`, for a team leader's own tools):
that object — never the run's `run_context.dependencies`, which a caller can
override — decides the slot, the tool scope, and the agent's own YAML tools.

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
            (validators)  │  (Scope tuple) │ (toolsets.json)│ (backend)
                          ▼               ▼              ▼          ▼
                    PreflightError    resolve_scope   list/describe  MapepireBackend
                          │               │          (no network)   (pooled job)
                          └───────────────┴──────────────┴──────────┘
                                          ▼
                                  Envelope (canonical JSON)
```

Each method is thin: it **validates** its inputs (preflight), **resolves the
per-call scope**, then either **delegates** to local discovery (no network) or
**dispatches** one call to the backend and returns its normalized result. All
four collaborators return — or are folded into — an `Envelope`.

## Package layout

One concern per submodule:

| Module | Responsibility |
|---|---|
| [`envelope.py`](./envelope.py) | `Envelope` (dict + typed accessors), `Source` enum, error codes, `PreflightError`, factories |
| [`sql.py`](./sql.py) | Pure SQL builders — literal escaping, `QCMDEXC` wrapper, `SERVICES_INFO` query |
| [`preflight.py`](./preflight.py) | Pure validators / coercers returning `PreflightError \| None` (or a value), including the read-only SQL gate (`require_read_only_sql`) |
| [`scope.py`](./scope.py) | Per-call tool-scope resolution (`Scope`) |
| [`discovery.py`](./discovery.py) | Local list/describe from `toolsets.json` — **never touches the IBM i** |
| [`backends/base.py`](./backends/base.py) | `IBMiBackend` — the one-method transport seam (`dispatch(server_tool, params) → Envelope`) |
| [`backends/mapepire.py`](./backends/mapepire.py) | `MapepireBackend` — builtin tool → catalog SQL, YAML parameter validation + binding, the bound connection (`resolve_target`) and its read-only gate, `QueryResult → Envelope` |
| [`toolkit.py`](./toolkit.py) | `IBMiToolkit` — Agno wiring, the describe→run gate, the dispatch chokepoint, thin methods |

The wire client (`connection.py`, `protocol.py`, `pool.py`) lives in the
top-level [`mapepire/`](../../../mapepire/) package.

## Design principles (what was built, and why)

The toolkit is **behavior-stable but type-first**. A few deliberate choices keep
the source small and the wire contract fixed:

1. **Typed reads, dict writes.** `Envelope` stays a `dict` subclass (the wire
   format *is* a dict, serialized once in `__str__`), but exposes read-only
   accessors (`.ok`, `.data`, `.error_code`, `.elapsed_ms`) so branching logic
   reads attributes instead of poking string keys. The LLM-facing JSON is
   byte-for-byte unchanged.
2. **Closed vocabularies are enums.** `ixora.source` is a `Source` `StrEnum`
   (`preflight` / `mapepire` / `runtime` / `python`). A `StrEnum` member *is* its
   string, so it serializes and compares exactly like the old bare strings while
   the call sites stay typed.
3. **The per-call scope is a value, not a 4-tuple.** `resolve_scope(...)` returns
   a `Scope` `NamedTuple` — callers read `scope.toolsets` / `scope.allowed`, and
   `Scope.search_space(...)` centralizes the "search my toolsets, or all of them
   if unrestricted" rule that used to be copy-pasted at every discovery site.
4. **One dispatch chokepoint, one transport seam.** Every IBM i call flows
   through `toolkit._dispatch` → `IBMiBackend.dispatch`. The backend owns only
   the final transport and never raises: it returns a fully formed `Envelope`
   for success and failure alike, so the toolkit's prologue (preflight, scope,
   HITL) is the whole security boundary. Tests supply fake backends.
5. **Discovery is offline and separate.** `list_tools` / `describe_tool` /
   `list_toolsets` read `toolsets.json` only — they never touch the IBM i — so
   that logic lives in `discovery.py`, leaving `toolkit.py` focused on the Agno
   contract.
6. **Validation returns values, not exceptions.** `preflight.py` functions
   return `PreflightError | None` (or a parsed value); the call site converts a
   non-`None` error into an `Envelope`. No control flow by exception inside the
   toolkit.

## Envelope shape

Every tool — successful or failed — returns the same nested shape:

```json
{
  "ok": false,
  "command": "run_sql",
  "error": {"code": "PREFLIGHT_READ_ONLY_VIOLATION", "message": "...", "details": {}},
  "meta": {"ran_as": "OHINSPECT@ACMEDEV", "connection": "ohinspect@acmedev", "via": "binding"},
  "ixora": {"tool": "run_sql", "elapsed_ms": 12.34, "source": "preflight"}
}
```

Once a call has resolved its connection, `meta` records which user profile ran
it on which system (`ran_as`), through which connection, and whether the slot's
binding or the caller's default connection chose it (`via`); who asked is the
run's `user_id`.

`ixora.source` (a `Source` member) is one of:

- `preflight` — Python-side validation rejected the call before it left the toolkit
- `mapepire` — the statement ran on the IBM i (success, or a Db2 failure it reported)
- `runtime` — the call never produced a usable result (unreachable, timeout, auth failure, unknown tool)
- `python` — synthetic success built inside the toolkit (e.g. `list_tools`, `describe_tool`)

Error-code prefixes let the LLM branch without string-matching:

- `PREFLIGHT_*` — Python-side mistake (bad args, out-of-scope tool, missing `describe_tool`, `PREFLIGHT_READ_ONLY_VIOLATION`)
- `RUNTIME_*` — the call failed before or outside Db2: `RUNTIME_PROFILE_UNBOUND` (no connection bound to the agent's slot; the message names the `ixora agents bind` command) / `RUNTIME_CONNECTION_UNAVAILABLE` (the bound connection is gone or its stored password cannot be decrypted) / `RUNTIME_MAPEPIRE_UNREACHABLE` / `RUNTIME_MAPEPIRE_TIMEOUT` / `RUNTIME_MAPEPIRE_AUTH_FAILED` / `RUNTIME_TOOL_NOT_FOUND` / `RUNTIME_CL_COMMAND_FAILED`
- `SQL_ERROR` — Db2 rejected the statement; `error.details` carries the SQLSTATE / SQLCODE

## Exposed tools

Constructed via `IBMiToolkit(toolsets=[...])`. All tools register as Agno
functions; `validate_and_run_sql`, `run_cl`, and `run_write_tool` additionally
require user confirmation (HITL). Each toolkit method maps to one builtin call the backend
re-expresses as catalog SQL (the names below are the historical
`ibmi-mcp-server` builtins, kept as the dispatch vocabulary), or, for
discovery, to a local read of `toolsets.json`:

| Toolkit method | Backed by |
|---|---|
| `validate_and_run_sql(statement)` | `execute_sql` (confirmation-gated; the lexical read-only gate runs first, no parse round trip) |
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
| `run_tool(tool_name, parameters="")` | the YAML tool's `statement`, parameters validated against its `parameters` spec and bound as `?` markers (requires prior `describe_tool`); refuses tools declared `security.readOnly: false` |
| `run_write_tool(tool_name, parameters="")` | the same, for tools declared `security.readOnly: false` only (confirmation-gated; requires prior `describe_tool`) |

`run_sql(statement)` exists on the class (→ `execute_sql`) but is **not**
registered — the LLM-facing SQL entry is `validate_and_run_sql`.

### The list → describe → run workflow

`run_tool` and `run_write_tool` are gated by a pre-hook
(`_require_schema_disclosed`): for any given `tool_name`, the agent MUST call
`describe_tool(tool_name)` first in the same session. If it doesn't, Agno converts the `AgentRunException` into a recoverable
tool failure (`PREFLIGHT_SCHEMA_NOT_DISCLOSED`) so the model self-corrects:

```
list_tools()
  → describe_tool("active_job_info")
  → run_tool("active_job_info", {"limit": 10})
```

Discovery (`list_tools` / `describe_tool`) is **local** — it reads
`tools/toolsets.json` (plus per-agent YAML) and never touches the IBM i. Only
execution (`run_tool` / `run_write_tool`) and the SQL/CL methods open a job. Successful
`describe_tool` calls record the tool name in
`run_context.session_state["ibmi_described"]`, which the pre-hook inspects.

Repo tool YAML is parsed once per process (`lru_cache`); after editing
`tools/*.yaml` run `uv run python parse_mcp_tools.py` and
`docker compose restart agentos-api` — there is no hot reload.

## Curating the tool surface

Scope comes from one of two places, in precedence order
(`scope.resolve_scope`):

1. **The calling agent's own `dependencies`** (stored manifest / Studio
   agents): `ibmi_toolsets`, `ibmi_extra_tools`, and `ibmi_extra_inventory`
   from the component's persisted `config.dependencies`. This **overrides** the
   instance defaults whenever any of the three keys is present. The run's
   `run_context.dependencies` is never read: agno merges caller-supplied
   dependencies over the agent's, so a caller could otherwise widen its scope.
2. **`toolsets=[...]` at `__init__`** (static agents): a curated list resolved
   at construction time.

`run_tool`, `describe_tool`, and the scope path of `list_tools()` enforce the
same allowlist (`preflight.require_toolset_scope`): names inside the resolved
toolsets **or** in the extras list pass; anything else is rejected with
`PREFLIGHT_TOOL_NOT_IN_SCOPE`. A tool in scope per `toolsets.json` whose YAML
definition cannot be found (or is `enabled: false`) fails with
`RUNTIME_TOOL_NOT_FOUND`.

```python
# Static agent — construction-time toolset scope
IBMiToolkit(toolsets=["performance", "daily_health"])

# Shared singleton (registry) — no scope at __init__; scope comes per-call
# from the calling agent's own dependencies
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
   `QCMDEXC` is a stored-procedure `CALL`, which the JDBC read-only floor
   permits, so this verb gate is the real guard on CL.
3. **Read-only SQL floor, per connection.** Every IBM i job is opened with
   its connection's JDBC options, which always carry `access` (`read only`,
   `read call` — the default: SELECT plus stored-procedure CALL — or `all`), so
   the driver itself refuses writes (JT400 answers `SQLSTATE 42505`, SQLCODE
   `-99999`, "Connection authorization failure occurred"; verified live).
   Ahead of that, unless the connection's access is `all`,
   `require_read_only_sql` in [`preflight.py`](./preflight.py) fails fast on
   anything whose first token is not `SELECT`/`WITH`/`VALUES` (plus `CALL` for
   `read call`), on a second `;`-separated statement, on a data-change table
   reference (`FINAL` / `NEW` / `OLD TABLE (...)`), and on statements over
   10 000 characters. There is no parse round trip on the execute path: a
   syntax error surfaces from Db2 at execution. The data-change check is the
   one the driver does not make: JT400 treats
   `SELECT ... FROM FINAL TABLE (INSERT ...)` as a query, so under
   `access=read call` the INSERT inside runs (verified live against a QTEMP
   file; `tests/live` pins it). `run_tool` and `run_write_tool` apply the
   lexical gate to the bound YAML statement, so an agent's inline YAML cannot
   smuggle a write past its connection. A connection with `access=all` opens
   the job for writes and switches the lexical gate off; HITL confirmation on
   `validate_and_run_sql` / `run_cl` / `run_write_tool` is then the only brake.
   Note that Agno collects the confirmation *before* the method runs, so a
   rejected write is reported after the user approved it.
4. **Small agent surface.** Only the toolkit's own methods are registered — the
   raw builtins (`execute_sql`, `execute_cl_command`, …) are never agent-visible,
   so HITL is enforced at exactly the method the model calls. A YAML tool
   declared `security.readOnly: false` runs only through the
   confirmation-gated `run_write_tool`; `run_tool` refuses it and names
   `run_write_tool`.
5. **Scope curation.** The scope gate is resolved per call from the calling
   agent's stored definition; neither the LLM nor the run's caller can widen it.
6. **Structured logs.** Every dispatch emits one `ibmi.invoke` log line with
   tool name, builtin name, param count, elapsed time, and error code — **never**
   raw SQL or parameters. `app/factory.py` prints it, fields included, to stderr.
7. **Bind parameters only.** The backend never interpolates a caller value into
   SQL: YAML `:name` markers become positional `?` binds, and arrays expand to
   `IN (?, ?, ?)`. The only string assembly is of fixed catalog-SQL fragments.

## Dispatch pipeline

`toolkit.py:_dispatch()` is the single chokepoint for every IBM i call:

```
method(args, agent=…, team=…)
  → _dispatch(server_tool, params, caller=agent or team, envelope_tool=...)
  → MapepireBackend.dispatch(server_tool, params, agent=caller)
       build_builtin_call() or find_yaml_tool() + validate_tool_parameters()
                            + bind_named_parameters()
       resolve_target(caller, yaml tool name | None, user_id)   (worker thread)
           slot: dependencies.ibmi_tool_profiles[tool]
                 → ibmi_default_profile → "default" (no ibmi_profiles)
                 → none: PREFLIGHT_TOOL_NOT_IN_SCOPE, names tools.profile
           → the bound connection's ConnectionTarget (pinned server, options),
             else the run user's default connection when the agent is theirs
       lexical read-only gate unless target.access == "all"
       pool[target.pool_key].execute(sql, params, max_rows=IBMI_MAX_ROWS,
                                     deadline=MCP_TOOL_TIMEOUT_SECONDS)
  → QueryResult → Envelope + meta.ran_as / connection / via  (source: "mapepire")
       | on transport/auth/timeout failure → error envelope   (source: "runtime")
  → structured log line
  → return Envelope
```

Pools (`mapepire/pool.py`) are keyed `conn:<connection_id>:v<credential_version>`,
so a changed password or certificate opens a fresh pool: at most `MAPEPIRE_POOL_MAX_SIZE` jobs
each, idle jobs closed by a background sweeper after
`MAPEPIRE_POOL_IDLE_TIMEOUT_SECONDS`, at most `MAPEPIRE_MAX_POOLS` pools with
LRU eviction of idle ones, all drained by the lifespan in `app/factory.py` on
shutdown. Pools are per-process, so the API runs a single uvicorn worker.
Results past `IBMI_MAX_ROWS` are truncated and flagged in `meta`: each call
fetches one row past its cap, so a result that exactly fills it is not flagged.

> **Shared-instance note.** The registry registers a single
> `IBMiToolkit(name="ibmi")` that backs every DB-rehydrated (builder-created)
> agent, and the static agents construct their own instances under the same
> name. Agno binds a stored tool by `(toolkit, name)`, and since there is only
> one backend now the shared identity is what we want: `IBMI_TOOLKIT_NAME` in
> `agents/tools/ibmi_studio_shared.py` is the single source of that name. Agents
> saved under the old `ibmi-cli` name must be re-saved (`ixora agents apply`).

## Construction

```python
from agents.tools.ibmi import IBMiToolkit

tools = IBMiToolkit(
    toolsets=["performance"],   # scope via named toolsets (static agents)
    request_timeout=60,         # optional; defaults to MCP_TOOL_TIMEOUT_SECONDS
)
```

Credentials are never passed in: the backend resolves the connection bound to
the calling agent's profile slot on every call (`ixora agents bind`), and the
connections service reveals its stored password from the vault.

`ExploreBackend` (the `backend=` argument, used by `POST /connections/{ref}/explore`
for `ixora explore`) runs the same methods on one connection outside any agent
run, with no profile resolution: the target is the caller's own connection from
`ConnectionsService.explore_target`, its `access` capped at `read call`. SQL the
caller supplies (`run_sql`, the bound `run_tool` statement) passes
`require_explore_sql` whatever the access: one SELECT/WITH/VALUES statement and a
deny-list of routines that act outside the query (QCMDEXC, HTTP and email, IFS
writers, renames, and deletes, destructive queue and user index reads, MQ,
inquiry replies, user profile and validation list changes, `NEXT VALUE FOR`), a
guardrail rather than a complete list. Only the exploration methods dispatch (`run_cl` and `run_write_tool` are
refused), on the connection's own explore pool (`EXPLORE_POOL`: two jobs, a 10 s
wait); `validate_sql` parses with the connection's naming; `stamp()` records
`meta.via = "explore"`.

## Related

- [`docs/agent-builder.md`](../../../docs/agent-builder.md) — agent builder, IBM i toolkit, YAML tools
- [`tools/*.yaml`](../../../tools/) — YAML tool definitions consumed by `run_tool` / `describe_tool`
