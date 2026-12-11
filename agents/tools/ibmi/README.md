# IBM i toolkit

`IBMiToolkit` is the Agno toolkit that gives agents IBM i access. It runs every call inside the API process over the Mapepire WebSocket protocol (port 8076 on the IBM i). There is no MCP server and no CLI subprocess in the path.

- **Small, fixed surface.** The toolkit registers only its own 13 methods (14 when constructed with `toolsets=`), however many YAML toolsets exist. Agents reach YAML tools through `list_tools` → `describe_tool` → `run_tool`. This is progressive disclosure.
- **Runs as a stored connection.** Each call runs on the connection of the calling agent's `ibmi` source, or on a connection a person named for the run (see [Which connection a call runs on](#which-connection-a-call-runs-on)). Credentials are never passed to the toolkit.
- **One result shape.** Every method returns an `Envelope`: a `dict` that serializes to canonical JSON for the model and exposes typed accessors (`env.ok`, `env.data`, `env.error_code`, `env.elapsed_ms`) for Python callers.
- **No setup.** There is no connection to open. Pools are created on the first call and owned by the process.

## Package layout

| Module | Responsibility |
|---|---|
| [`envelope.py`](./envelope.py) | `Envelope`, the `Source` enum, error codes, `PreflightError` |
| [`sql.py`](./sql.py) | Pure SQL builders: literal escaping, the `QCMDEXC` wrapper, the `SERVICES_INFO` query |
| [`preflight.py`](./preflight.py) | Pure validators, including the read-only SQL gates `require_read_only_sql` and `require_explore_sql` |
| [`scope.py`](./scope.py) | Per-call tool scope (`Scope`, `resolve_scope`) |
| [`discovery.py`](./discovery.py) | `list_tools` / `describe_tool` / `list_toolsets` from `toolsets.json`; never touches the IBM i |
| [`backends/base.py`](./backends/base.py) | `IBMiBackend`, the one-method transport seam: `dispatch(server_tool, params) → Envelope` |
| [`backends/mapepire.py`](./backends/mapepire.py) | `MapepireBackend`: builtin call → catalog SQL, YAML parameter validation and binding, connection resolution, the read-only gate, result → `Envelope`. Also `ExploreBackend` |
| [`toolkit.py`](./toolkit.py) | `IBMiToolkit`: Agno registration, the describe → run gate, the dispatch chokepoint, one thin method per tool |

The Mapepire wire client (`connection.py`, `protocol.py`, `pool.py`) lives in the top-level [`mapepire/`](../../../mapepire/) package.

## Tools

All methods register as Agno functions. `validate_and_run_sql`, `run_cl`, and `run_write_tool` require user confirmation (HITL). The "Backed by" names are the builtin tool names from the retired `ibmi-mcp-server`; the backend keeps them as its dispatch vocabulary and runs the same catalog SQL.

| Method | Backed by |
|---|---|
| `validate_and_run_sql(statement)` | `execute_sql`. Confirmation-gated. The lexical read-only gate runs first; there is no separate parse round trip, so a syntax error comes back from Db2 at execution. The envelope's tool label is `run_sql`. |
| `validate_sql(statement)` | `validate_query`. Lists the objects a statement references. It does not check validity or that the objects exist: an invalid statement and `VALUES 1` both return an empty list. |
| `run_cl(command)` | `execute_sql` of `QSYS2.QCMDEXC(...)`. Only the verbs `DSP`, `RTV`, `PRT`, and `CHK` pass, unless the toolkit was built with `cl_read_only=False`. Confirmation-gated. Errors never echo the command. |
| `list_schemas(filter_pattern="")` | `list_schemas`, with `Q*` and `SYS*` schemas included |
| `list_tables(schema)` | `list_tables_in_schema` |
| `list_columns(schema, table)` | `get_table_columns` |
| `list_related(schema, table, object_type="")` | `get_related_objects` (`SYSTOOLS.RELATED_OBJECTS`), with an optional type filter |
| `describe(object_name, object_type="TABLE")` | `describe_sql_object`; splits `SCHEMA.OBJECT` |
| `discover_services(service_name_filter="")` | `execute_sql` of a `QSYS2.SERVICES_INFO` query |
| `list_tools(tool_path=None, toolsets=None)` | Local: reads `toolsets.json` and the agent's `ibmi_extra_inventory`, or one YAML file inside the workspace (`tool_path`) |
| `describe_tool(tool_name)` | Local: reads the tool's parameter schema from `toolsets.json` |
| `run_tool(tool_name, parameters="")` | The YAML tool's `statement`, parameters validated against its `parameters` spec and bound as `?` markers. Refuses tools declared `confirm: true`, and any statement but one SELECT, WITH or VALUES, whatever the connection's access. |
| `run_write_tool(tool_name, parameters="")` | The same, for `confirm: true` tools only. Confirmation-gated. |
| `list_toolsets()` | Local. Lists the toolsets in scope, or every toolset for an unscoped toolkit. |

`run_sql(statement)` exists on the class for internal callers and tests but is not registered. The model-facing SQL entry is `validate_and_run_sql`, so the model cannot skip confirmation.

### List, describe, run

The agent must call `describe_tool(tool_name)` in the same session before `run_tool` or `run_write_tool` for that tool:

```text
list_tools()
  → describe_tool("active_job_info")
  → run_tool("active_job_info", {"limit": 10})
```

- A successful `describe_tool` records the name in `run_context.session_state["ibmi_described"]`.
- A pre-hook (`_require_schema_disclosed`) checks that set. When the name is missing, Agno turns the `AgentRunException` into a recoverable tool failure, `PREFLIGHT_SCHEMA_NOT_DISCLOSED`, and the model calls `describe_tool` first.
- Discovery reads `tools/toolsets.json` and never opens an IBM i job. Only execution does.
- YAML tools are looked up in the calling agent's own `dependencies.ibmi_tools` first, then in the repo's `tools/*.yaml`. A tool with `enabled: false` counts as absent.
- Repo tool YAML is cached per process. After editing `tools/*.yaml`, run `uv run python parse_mcp_tools.py` and `docker compose restart agentos-api`.

## Tool scope

`scope.resolve_scope` decides which YAML tools a call may use, in this order:

1. **The calling agent's own stored `dependencies`** (manifest and Studio agents): `ibmi_toolsets`, `ibmi_extra_tools`, and `ibmi_extra_inventory`. When any of the three keys is present, they replace the toolkit's defaults.
2. **`toolsets=[...]` at construction**, for a toolkit built directly, as tests do. A code-defined agent that carries `IBMiToolkit` is refused at run time (409 `agent_needs_conversion`).

The run's `run_context.dependencies` is never read. Agno merges caller-supplied dependencies over the agent's, so reading them would let a caller widen its own scope.

`run_tool`, `describe_tool`, and scoped `list_tools` all apply the same check (`preflight.require_toolset_scope`):

- A tool in a resolved toolset or in the extras list passes.
- Any other tool fails with `PREFLIGHT_TOOL_NOT_IN_SCOPE`.
- A tool in scope whose YAML is missing or `enabled: false` fails with `RUNTIME_TOOL_NOT_FOUND`.
- A scoped agent with an empty allow set gets no tools (fail closed). An unscoped agent can use every tool.

```python
# A toolkit built directly: scope fixed at construction
IBMiToolkit(toolsets=["performance", "daily_health"])

# Shared registry instance: scope comes per call from the calling agent
IBMiToolkit()
```

## Which connection a call runs on

`runtime.resolve.resolve_target` picks the connection for every call. The agent object decides, never the run's dependencies.

1. **Source.** A YAML tool runs on the source in `dependencies.ibmi_tool_sources[tool]`. The built-in tools and the curated toolsets run on `ibmi_default_source`. Apply wrote both from the manifest.
2. **Run override.** When the manifest sets `allow_override: true` and a person named another connection for this source when starting the run (`agents run --connection`), the call runs on that connection, with `via` `override`.
3. **The source's connection.** Otherwise the call runs on the connection that `dependencies.sources[source].connection` names, with `via` `agent`.

The source's stored `access` caps the call on an override too: a `read_only` source runs at JDBC access `read call` on its own pool. Who calls does not change the connection.

The call is refused with `RUNTIME_CONNECTION_UNAVAILABLE`, and the message says why, when:

- the agent is code-defined, or is a stored agent, team or workflow that no manifest defines (`AgentNeedsConversion`);
- a stored component shares its id with a code component (`ShadowedAgent`);
- the source names no connection, or its connection was removed (`SourceConnectionGone`);
- the connection's owner is disabled (`ConnectionOwnerDisabled`);
- an overridden run has no record of its connections, or one of them was removed (`OverrideConnectionGone`);
- the person or service account that submitted a queued run is no longer active (`SubmitterInactive`);
- the stored connection or its password cannot be read (`ConnectionsError`, `VaultError`).

A scheduled run, a Company Task and a team member's call use the same sources. The agent runtime model is in [`docs/agent-runtime/`](../../../docs/agent-runtime/).

## Envelope

Every tool returns the same shape, on success and on failure:

```json
{
  "ok": false,
  "command": "run_sql",
  "error": {"code": "PREFLIGHT_READ_ONLY_VIOLATION", "message": "...", "details": {}},
  "meta": {"ran_as": "INSPECT@ACMEDEV", "connection": "inspect@acmedev", "via": "agent"},
  "ixora": {"tool": "run_sql", "elapsed_ms": 12.34, "source": "preflight"}
}
```

`meta` is set once the call has resolved its connection:

- `ran_as`: the IBM i user profile and system, `<USER>@<system>`.
- `connection`: the stored connection's name.
- `via`: `agent` (the connection of the agent's source), `override` (a connection a person named for the run), or `explore` (an `ixora explore` call).

The person who asked is the run's `user_id`.

`ixora.source` is one of:

- `preflight`: toolkit validation rejected the call before it left Python.
- `mapepire`: the statement ran on the IBM i. It succeeded, or Db2 reported the failure.
- `runtime`: the call produced no usable result (unreachable host, timeout, sign-on failure, unknown tool, no connection).
- `python`: a result built inside the toolkit, such as `list_tools`.

Error-code prefixes let the model branch without matching message text:

- `PREFLIGHT_*`: a mistake caught in Python. Examples: bad arguments, `PREFLIGHT_TOOL_NOT_IN_SCOPE`, `PREFLIGHT_SCHEMA_NOT_DISCLOSED`, `PREFLIGHT_READ_ONLY_VIOLATION`.
- `RUNTIME_*`: the call failed before or outside Db2.
  - `RUNTIME_CONNECTION_UNAVAILABLE`: the call has no connection to run on, or its connection cannot be used ([Which connection a call runs on](#which-connection-a-call-runs-on)), or its stored password cannot be decrypted.
  - `RUNTIME_MAPEPIRE_UNREACHABLE`: the host cannot be reached, or its TLS certificate no longer matches the pinned one. An unreachable host's message names `ixora connections check <name>` but not why it failed (refused, no such host, ...): the owner may point the host name at any address, so the reason goes to the server log only. For a renewed certificate the message names `ixora connections update <name> --trust-new-certificate`.
  - `RUNTIME_MAPEPIRE_TIMEOUT`, `RUNTIME_MAPEPIRE_AUTH_FAILED`, `RUNTIME_TOOL_NOT_FOUND`, `RUNTIME_CL_COMMAND_FAILED` (`QCMDEXC` returned -1; the CPF message is in the job log).
  - `RUNTIME_RESULT_TOO_LARGE`: the result would take too much memory. The statement is fine. With `details.retry_later` false, ask for fewer columns or rows; with it true, other results are holding the memory for now (your other queries, or other runs), so run it again later.
- `SQL_ERROR`: Db2 rejected the statement. `error.details` carries `sql_state` and `sql_rc`.

## Security invariants

These are enforced in code, not by convention:

1. **Bind parameters only.** No caller value is interpolated into SQL. YAML `:name` markers become positional `?` binds, and arrays expand to `IN (?, ?, ?)`. The only string assembly is of fixed catalog-SQL fragments. Literals in those fragments go through `_escape_sql_literal` in [`sql.py`](./sql.py).
2. **Read-only CL by default.** `run_cl` allows only `DSP`, `RTV`, `PRT`, and `CHK` verbs and rejects control characters. The gate is set when the toolkit is built (`IBMiToolkit(cl_read_only=False)` lifts it), never by the model. Every manifest agent runs on the shared toolkit the registry builds, which keeps the gate, and no deployed agent lifts it. `QCMDEXC` is a stored-procedure `CALL`, which `access=read call` permits, so this verb check is the real guard on CL.
3. **Read-only SQL floor per connection.** Every IBM i job opens with its connection's JDBC `access` option: `read only`, `read call` (the default: `SELECT` plus `CALL`), or `all`.
   - The driver refuses writes under `read only` and `read call` (JT400 answers SQLSTATE `42505`, SQLCODE `-99999`).
   - `require_read_only_sql` also rejects, before any round trip (unless access is `all`; `run_tool` always): a first token other than `SELECT`, `WITH`, or `VALUES` (plus `CALL` under `read call`); a second `;`-separated statement; a data-change table reference (`FINAL`, `NEW`, or `OLD TABLE (...)`); and statements over 10,000 characters.
   - The data-change check covers a gap in the driver: JT400 treats `SELECT ... FROM FINAL TABLE (INSERT ...)` as a query and runs the insert under `access=read call`. `tests/live` pins this.
   - `run_write_tool` applies the same gate to the bound YAML statement, so an agent's inline YAML cannot slip a write past its connection. `run_tool` asks no one, so it applies the gate with no `CALL` whatever the access: only one SELECT, WITH or VALUES statement runs without confirmation.
   - With `access=all`, the job accepts writes and the lexical gate is off for `validate_and_run_sql` and `run_write_tool`. HITL confirmation on `validate_and_run_sql`, `run_cl`, and `run_write_tool` is then the only brake. Agno collects the confirmation before the method runs, so a rejected write is reported after the user approved it.
4. **Small agent surface.** The raw builtins (`execute_sql` and the others) are never visible to the agent, so HITL applies at exactly the method the model calls. A YAML tool declared `confirm: true` runs only through `run_write_tool`; `run_tool` refuses it and names `run_write_tool`.
5. **Scope comes from the stored definition.** Neither the model nor the run's caller can widen it.
6. **No SQL in logs.** Each dispatch logs one `ibmi.invoke` line with the tool name, builtin name, parameter count, elapsed time, and error code, never the SQL or parameter values. `app/factory.py` prints it, with its fields, to stderr.

## Dispatch pipeline

`toolkit._dispatch()` is the single chokepoint for every IBM i call:

```text
method(args, agent=…, team=…)
  → _dispatch(server_tool, params, caller=agent or team)
  → MapepireBackend.dispatch(server_tool, params, agent=caller)
       build_builtin_call(), or find_yaml_tool() + validate_tool_parameters() + bind_named_parameters()
       resolve_target(caller, yaml tool name or None, run_id=…, marked=…)   (in a worker thread)
       lexical read-only gate: run_tool always (no CALL); the others unless the connection's access is "all"
       pool[target.pool_key].execute(sql, binds, max_rows=cap+1, timeout=request_timeout)
  → Envelope with meta.ran_as / connection / via   (source "mapepire"; "runtime" on transport, sign-on, or timeout failure)
  → ibmi.invoke log line
  → return Envelope
```

The backend never raises. It returns a complete `Envelope` for success and failure, so the toolkit's prologue (validation, scope, HITL) is the whole security boundary. Tests supply fake backends through `IBMiToolkit(backend=...)`.

### Limits and pools

| Setting | Default | Effect |
|---|---|---|
| `MCP_TOOL_TIMEOUT_SECONDS` | `30` | Per-call timeout. Keeps its historical name. |
| `IBMI_MAX_ROWS` | `1000` | Row cap for SQL and YAML tools. `list_schemas` and `list_tables` cap at 100; `describe` at 20,000. |
| `MAPEPIRE_POOL_MAX_SIZE` | `8` | Jobs per pool |
| `MAPEPIRE_POOL_MIN_IDLE` | `1` | Idle jobs the sweeper keeps open |
| `MAPEPIRE_POOL_IDLE_TIMEOUT_SECONDS` | `300` | Idle time before the sweeper closes a job |
| `MAPEPIRE_MAX_POOLS` | `32` | Pools per process; the least-recently-used idle pool is evicted past this |

- A result past its cap is truncated and flagged in `meta`. Each call fetches one row past the cap, so a result that exactly fills it is not flagged.
- Pools (`mapepire/pool.py`) are keyed `conn:<connection_id>:v<credential_version>`, so a changed password or certificate opens a fresh pool.
- The lifespan in `app/factory.py` drains every pool on shutdown.
- Pools live in process memory, so the API runs a single uvicorn worker.

## Exploration

`ExploreBackend` serves `POST /connections/{ref}/explore`, which backs `ixora explore`. It runs the toolkit's methods on one of the caller's own connections, outside any agent run:

- The target comes from `ConnectionsService.explore_target`, with `access` capped at `read call`. No agent source is involved.
- SQL the caller supplies (`run_sql` and the bound `run_tool` statement) must pass `require_explore_sql` whatever the access: one `SELECT`, `WITH`, or `VALUES` statement, and none of a deny-list of routines that act outside the query. The deny-list covers `QCMDEXC`, HTTP and email, IFS writers, renames and deletes, destructive queue and user-index reads, MQ, inquiry replies, user profile and validation list changes, and `NEXT VALUE FOR`. It is a guardrail, not a complete list.
- `run_cl` and `run_write_tool` are refused.
- Calls use the connection's own explore pool (`EXPLORE_POOL`: at most two jobs, a 10-second wait for a free one).
- `validate_sql` parses with the connection's `naming` option.
- `stamp()` sets `meta.via` to `explore`.

## Construction

```python
from agents.tools.ibmi import IBMiToolkit

tools = IBMiToolkit(
    toolsets=["performance"],   # scope fixed at construction
    request_timeout=60,         # optional; default MCP_TOOL_TIMEOUT_SECONDS
)
```

Every instance uses the toolkit name `ibmi`. The registry registers one shared `IBMiToolkit(name="ibmi")` for every stored agent. Agno binds a stored tool by `(toolkit, name)`, so the shared name is required. `IBMI_TOOLKIT_NAME` in `agents/tools/ibmi_studio_shared.py` is its single source.

## Design notes

- `Envelope` stays a `dict` subclass because the wire format is a dict, serialized once in `__str__`. The typed accessors are read-only.
- Closed vocabularies are `StrEnum`s (`Source`). A member is its string, so it serializes and compares like a plain string.
- `Scope` is a `NamedTuple`. `Scope.search_space(...)` holds the one rule for which toolsets discovery searches.
- Validators in `preflight.py` return `PreflightError | None` (or a parsed value). The call site turns an error into an `Envelope`; the toolkit does not use exceptions for control flow.

## Related

- [`docs/agent-builder.md`](../../../docs/agent-builder.md): building agents: manifests, apply, SQL tool YAML
- [`docs/architecture.md`](../../../docs/architecture.md): tool pipeline
- [`tools/*.yaml`](../../../tools/): the YAML tool definitions `describe_tool` and `run_tool` read
