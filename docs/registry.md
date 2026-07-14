# Agno Registry

The registry populates AgentOS Studio's `/registry` endpoint with tool metadata, models, and database connections. It also handles **MCP tool rehydration** — reconnecting agents loaded from the database to the live MCP server.

## How It Works

```
tools/toolsets.json ──► create_toolset_toolkit() ──┐
agents/config.py   ──► create_model_entries()   ──┤
db/ (package)      ──► create_db_entries()       ──┼──► IxoraRegistry ──► AgentOS
                       create_vector_db_entries()──┘
```

`app/factory.py` calls `create_registry()` at startup and passes the result to `AgentOS(registry=...)`.

## Modules

### `registry/__init__.py`

- **`IxoraRegistry`** — Dataclass subclass of Agno's `Registry`. On init, scans all registered toolkit functions and collects names where `entrypoint is None` (MCP tools). Overrides `rehydrate_function()` to return live `MCPTools` connections for MCP tools and standard `Function` objects for everything else.
- **`create_registry()`** — Assembly point. Reads `tools/toolsets.json`, calls the sub-factories, and returns a populated `IxoraRegistry`.

### `registry/toolsets.py`

- **`create_toolset_toolkit(name, toolset_data)`** — Converts one toolset entry from `toolsets.json` into an Agno `Toolkit` with metadata-only `Function` entries (`entrypoint=None`). Uses `auto_register=False` since entrypoint-less functions are skipped by the normal registration path.
- **`_build_parameters(param_defs)`** — Translates YAML parameter definitions into JSON Schema for Studio display.

### `registry/models.py`

- **`create_model_entries()`** — Returns `Model` instances for `DEFAULT_MODEL_ID`, `DEFAULT_TEAM_MODEL_ID`, and the `IXORA_MODELS` catalog entries (deduplicated; malformed catalog entries are logged and skipped).

### `registry/databases.py`

- **`create_db_entries()`** — Returns the shared PostgreSQL storage instance.
- **`create_vector_db_entries()`** — Returns `PgVector` instances for the platform's knowledge tables (see `registry/databases.py` for the current set).

## MCP Tool Rehydration

When an agent is saved to the database, its tools are serialized as dictionaries. When loaded back, the registry must reconstruct working tool instances.

The challenge: MCP tools have no Python entrypoint — they execute via HTTP to the MCP server. Standard Agno rehydration would produce a `Function` with `entrypoint=None`, which is unusable.

`IxoraRegistry.rehydrate_function()` solves this:

1. Check if the tool name is in `_mcp_tool_names` (built during `__post_init__`)
2. If yes → return `ixora_tools(include_tools=[name])` (live MCPTools connection)
3. If no → standard path: `Function.from_dict()` + entrypoint lookup

This distinction relies on MCP toolkit functions being registered with `entrypoint=None` in `create_toolset_toolkit()`, while real toolkits (like `IBMiToolkit`) have callable entrypoints.

## Adding Tools to the Registry

1. Edit YAML tool definitions in `tools/*.yaml`
2. Run `uv run python parse_mcp_tools.py` to regenerate `tools/toolsets.json`
3. The registry picks up the new tools on next startup
