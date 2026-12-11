# toolbox

This package runs the non-IBM i sources of an `ixora/v3` agent through MCP Toolbox for Databases 1.19. A `type: ibmi` source still runs natively through `IBMiToolkit` over Mapepire, and this package leaves it, its `ibmi-sql` tools and its `prebuilt` entries alone.

| Module | What it does |
|---|---|
| `render.py` | Writes the Toolbox YAML for a manifest's sources, tools and prebuilt entries, and reads the vendored prebuilt files |
| `supervisor.py` | Runs the Toolbox child processes on 127.0.0.1, one per process key, shared by the runs that lease it and stopped when idle |
| `service.py` | The interface the server codes against: `render`, `validate`, `call`, `get_supervisor`, `set_loader`, the prebuilt helpers and `secret_value_ok` |
| `runtime.py` | `ToolboxMCPTools`, the agno `MCPTools` an agent runs with, `attach`, which the load hook in `app/_agent_load.py` calls, and the run's lease (`run_refusal` for the run guard, `lease_for_run` for the pre-hook) |
| `prebuilt/` | Toolbox's own prebuilt tool files, one per source type |

## How a configuration reaches Toolbox

`render()` writes Toolbox's flat format, with one `kind: source` or `kind: tool` document per item. It strips the Ixora keys (`access` on a source, `confirm` on a tool) and passes every other field through as written, so Toolbox validates them.

Toolbox replaces `${NAME}` in the raw text before it parses the YAML, which means the characters of a secret could change the configuration. The renderer therefore writes every string that holds a `${NAME}` reference as a single-quoted scalar, and the supervisor doubles each `'` in the value it puts in the child's environment. Every other `${` in a source or tool is written as `${ixora_lit:$}{`; Toolbox finds no `ixora_lit` variable, substitutes the default `$`, and does not scan its output again, so the tool sees the original text.

`secret_value_ok(value)` returns `None` when a value survives that path and a reason when it does not. Tested against Toolbox 1.19, quotes, `#`, `: `, braces, backslashes, `$`, non-ASCII text and leading or trailing spaces survive. A tab and a line break do not, and Toolbox treats an empty value as missing. For the same reason the renderer refuses (`SourceInvalid`) a source string that holds a reference next to a tab or a line break.

A read-only SQLite path becomes a `file:` URI, in which SQLite cuts the path at `?` or `#`, dropping `mode=ro`. The renderer percent-encodes `%`, `?` and `#` in the literal part of the path, and `validate()` refuses a referenced value that holds one of them (`sqlite_uri_refs` names those references).

The child's environment is exactly `PATH`, `HOME` and the names the loader returns, so a manifest cannot read the API's own environment. Each process's configuration file is `<DATA_DIR>/toolbox/<key digest>/<serial>/tools.yaml` with mode 0600, and it holds references only.

## What an agent can do

Two things decide it: the manifest and the database login. The manifest chooses the sources, the tools and the prebuilt collections, which tools are excluded, and which pause for approval (`confirm: true` on a tool, or a prebuilt entry's `confirm` list). Ixora adds no SQL check and no implicit confirmation.

For an `access: read_only` source (the default), the renderer adds the session setting each database offers: Postgres `queryParams.default_transaction_read_only: "on"`, MySQL `queryParams.transaction_read_only: "1"`, and SQLite `file:<path>?mode=ro`. A value the manifest sets itself is kept. These are connection defaults that SQL can change (a `SET` through `execute_sql` turns them off for the later `execute_sql` calls of the process, though not for its fixed tools, as "The processes" below says; and SQLite `ATTACH` writes other files), so the login's grants are the boundary. Other source types get no setting.

The renderer also adds connect timeouts unless the manifest sets them: Postgres `connectTimeout: 5` and MySQL `queryParams.timeout: 5s`. A Postgres source whose document sets no pool size gets a pool of 4 connections that close after 5 idle minutes (`queryParams.pool_max_conns: "4"`, `pool_max_conn_idle_time: "5m"`), because Toolbox's own default depends on the host's CPU count. A value the document sets goes to Toolbox as written, larger ones included.

## Prebuilt tools

`prebuilt/` holds the prebuilt files of Toolbox v1.19.0 (`internal/prebuiltconfigs/tools/` in googleapis/mcp-toolbox, Apache-2.0), copied unchanged and named after the source type they serve. For each type the file is the one named after the type, else the only file that declares that type alone, else the only file that declares it. Two types have no unambiguous file and are left out: `cloud-monitoring` and `cloud-sql-admin`. The variant files `alloydb-omni`, `looker-dev`, `looker-conversational-analytics` and `spanner-postgres` are also left out, because their types already have a file.

When a file declares several sources (the AlloyDB and Cloud SQL files also declare their admin and monitoring sources), only the tools of the source of the file's type are kept, and each collection is narrowed to them. The renderer drops the source and collection documents, points each tool's `source` at the manifest's source, and keeps the tool names. A placeholder that the file fills from its source document, such as Snowflake's `${SNOWFLAKE_DATABASE}`, takes the manifest source's value, else the placeholder's default.

A `prebuilt` entry is a source name, which attaches the type's `data` collection when the file has one and every tool otherwise, or a mapping:

```yaml
prebuilt:
  - source: shop
    toolsets: [data, monitor]   # any collection of the type; `all` = every tool
    exclude: [execute_sql]
    confirm: [list_locks]
```

Several entries for one source add up. An unknown collection or tool name raises `PrebuiltInvalid` with the valid names. One agent serves each tool name once, so a user tool or a second source cannot attach a name that is already attached.

To update the files for a new Toolbox release, copy the release's files with the rule above, run `tests/unit/test_toolbox_render.py`, and check that each rewritten file still parses with the new binary.

## The processes

A process key names what one Toolbox process serves: an agent version's own connections (`agent`), the same with a run's overrides (`override`), one connection for `ixora explore` (`explore`), or one explore `tool` call (`tool`, never shared). Each source in the key carries its connection id and credential version, so a `connections update` or an apply gives new runs a new key, and so a new process.

A run holds a lease on its process for its whole length. The run guard takes it for a REST run, the agent's pre-hook adopts it (or, for a background, Slack or in-process run, takes one on a process that already serves, and otherwise leaves the start to the toolkit's `connect`, which runs it off the event loop), and the toolkit releases it when agno closes it at the end of the run. Each tool call counts as in flight while it runs, on the process's pooled MCP client. The reaper stops a process only when it has no lease and no call, and it is draining or has been idle for `IXORA_TOOLBOX_IDLE_SECONDS` (default 900). An apply, a rollback, an `agents delete`, a `connections update` and a `connections remove` drain the processes they affect: runs that hold one finish on it. Disabling or removing a person stops the processes that hold their connections at once.

At most `IXORA_TOOLBOX_MAX_PROCESSES` (default 12) processes run. A start over that number stops the least recently used idle process (an `override` one first, then `explore`, then `agent`), or answers `503 toolbox_at_capacity` with `Retry-After: 5`.

Each process runs at most `IXORA_TOOLBOX_MAX_CALLS` (default 16) calls at once. A run's call that finds every slot taken waits for one on the event loop for up to the call timeout of 60 seconds; an `agents call` or an explore call holds a worker thread while it waits, so it waits 2 seconds. Then the call fails with nothing run: a tool error in a run, `503 toolbox_at_capacity` for `agents call`, and the error code `RUNTIME_TOOLBOX_AT_CAPACITY` in an explore answer. Explore's blocking steps run on 8 threads of their own, so slow explore calls never hold the threads that runs' Toolbox calls use. The cap matters most for MySQL, because Toolbox opens one MySQL session per call in flight with no limit of its own. A Postgres source's pool holds 4 sessions unless its document sets `pool_max_conns`.

A free-form SQL tool runs on a copy of its source named `<source>__free`, with a pool or client of its own, whenever the source also serves a fixed tool. A tool is free-form when it runs its caller's SQL: one whose type ends in `-execute-sql`, such as the prebuilt `execute_sql` (a managed type's tool is typed after its engine, so `postgres-execute-sql` on `cloud-sql-postgres` counts), and any tool with `templateParameters`, because Toolbox writes a template value into the statement as text. The renderer splits free-form tools this way on every Toolbox type except `sqlite`, where a copy would open the file a second time or, in memory, an empty database, and `bigquery`, whose protected write mode keeps one session per source. A `SET`, `USE` or `ALTER SESSION` sent through a free-form tool therefore stays on the sessions of the free-form tools and never reaches the fixed ones, and the read-only session default stays in force for the fixed tools. Callers of the free-form tools still share their sessions with each other. A manifest cannot name a source `…__free`. The copy doubles the pools of such a source, so with the defaults one `postgres` source that runs free-form SQL and sets no pool size holds at most 12 × 2 × 4 = 96 sessions over all processes; a login that several sources or agents use holds that many for each of them. A document that sets `pool_max_conns` raises that bound in proportion. The bound holds only for type `postgres`, because the renderer sets `pool_max_conns` on no other type: each pool of a managed Postgres type such as `cloud-sql-postgres` or `alloydb-postgres` keeps the driver's default size.

A start asks the loader (`set_loader`, `sources.service.load`) for the configuration and the secrets, writes the file, starts `toolbox --config … --address 127.0.0.1 --port <free port> --disable-reload --disable-version-check`, and polls `/healthz` for up to 15 seconds. When the child exits first, the error is Toolbox's own `Error:` line with every secret value masked. `IXORA_TOOLBOX_BIN` names the binary (default `toolbox` on `PATH`). The API image carries the binary on amd64 and arm64; a ppc64le image has none, and `available()` is false there.
