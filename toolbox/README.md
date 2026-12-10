# toolbox

This package runs the non-IBM i sources of an `ixora/v3` agent through MCP Toolbox for Databases 1.19. A `type: ibmi` source still runs natively through `IBMiToolkit` over Mapepire, and this package leaves it, its `ibmi-sql` tools and its `prebuilt` entries alone.

| Module | What it does |
|---|---|
| `render.py` | Writes the Toolbox YAML for a manifest's sources, tools and prebuilt entries, and reads the vendored prebuilt files |
| `supervisor.py` | Runs one Toolbox child process per agent on 127.0.0.1, started on first use and stopped when idle |
| `service.py` | The interface the server codes against: `render`, `validate`, `call`, `get_supervisor`, `set_loader`, the prebuilt helpers and `secret_value_ok` |
| `runtime.py` | `ToolboxMCPTools`, the agno `MCPTools` an agent runs with, and `attach`, which the load hook in `app/_agent_load.py` calls |
| `prebuilt/` | Toolbox's own prebuilt tool files, one per source type |

## How a configuration reaches Toolbox

`render()` writes Toolbox's flat format, with one `kind: source` or `kind: tool` document per item. It strips the Ixora keys (`access` on a source, `confirm` on a tool) and passes every other field through as written, so Toolbox validates them.

Toolbox replaces `${NAME}` in the raw text before it parses the YAML, which means the characters of a secret could change the configuration. The renderer therefore writes every string that holds a `${NAME}` reference as a single-quoted scalar, and the supervisor doubles each `'` in the value it puts in the child's environment. Every other `${` in a source or tool is written as `${ixora_lit:$}{`; Toolbox finds no `ixora_lit` variable, substitutes the default `$`, and does not scan its output again, so the tool sees the original text.

`secret_value_ok(value)` returns `None` when a value survives that path and a reason when it does not. Tested against Toolbox 1.19, quotes, `#`, `: `, braces, backslashes, `$`, non-ASCII text and leading or trailing spaces survive. A tab and a line break do not, and Toolbox treats an empty value as missing. For the same reason the renderer refuses (`SourceInvalid`) a source string that holds a reference next to a tab or a line break.

A read-only SQLite path becomes a `file:` URI, in which SQLite cuts the path at `?` or `#`, dropping `mode=ro`. The renderer percent-encodes `%`, `?` and `#` in the literal part of the path, and `validate()` refuses a referenced value that holds one of them (`sqlite_uri_refs` names those references).

The child's environment is exactly `PATH`, `HOME` and the names the loader returns, so a manifest cannot read the API's own environment. The configuration file is `<DATA_DIR>/toolbox/<agent_id>/tools.yaml` with mode 0600, and it holds references only.

## What an agent can do

Two things decide it: the manifest and the database login. The manifest chooses the sources, the tools and the prebuilt collections, which tools are excluded, and which pause for approval (`confirm: true` on a tool, or a prebuilt entry's `confirm` list). Ixora adds no SQL check and no implicit confirmation.

For an `access: read_only` source (the default), the renderer adds the session setting each database offers: Postgres `queryParams.default_transaction_read_only: "on"`, MySQL `queryParams.transaction_read_only: "1"`, and SQLite `file:<path>?mode=ro`. A value the manifest sets itself is kept. These are connection defaults that SQL can change (a `SET` through `execute_sql` turns them off, and SQLite `ATTACH` writes other files), so the login's grants are the boundary. Other source types get no setting.

The renderer also adds connect timeouts unless the manifest sets them: Postgres `connectTimeout: 5` and MySQL `queryParams.timeout: 5s`.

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

## The child process

`Supervisor.ensure(agent_id)` returns the port of the agent's child and starts it when it is not running. It asks the loader (`set_loader`) for the configuration and the secrets, writes the file, starts `toolbox --config … --address 127.0.0.1 --port <free port> --disable-reload --disable-version-check`, and polls `/healthz` for up to 15 seconds. When the child exits first, the error is Toolbox's own `Error:` line with every secret value masked.

A reaper thread stops a child that has not been used for `IXORA_TOOLBOX_IDLE_SECONDS` (default 900). `ensure` and `call` count as use; agno's tool calls go straight to the child, so the clock restarts at each run's connect. `restart` stops the child, and the next use starts it on the current configuration. `stop` also removes the agent's directory. `IXORA_TOOLBOX_BIN` names the binary (default `toolbox` on `PATH`). The API image carries the binary on amd64 and arm64; a ppc64le image has none, and `available()` is false there.
