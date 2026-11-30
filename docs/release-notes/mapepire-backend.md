# IBM i execution runs in the API over Mapepire

_Superseded in v1: an internal note between v1-dev builds, kept for history. It is not an upgrade path. v1 is a clean install from the 0.x preview: see [v1.md](v1.md)._

The AgentOS API runs every IBM i tool call itself, over the Mapepire WebSocket protocol (port 8076 on the IBM i by default). The `ibmi-mcp-server` container and the `ibmi` CLI subprocess backend are removed. This changes the stack shape, the environment variables, where IBM i credentials come from, and the toolkit name.

## What changed

- **Stack.** `docker compose up -d` starts three services: `carbon-ui` (:3000), `agentos-api` (:8000), and `agentos-db` (:5432). `compose.yaml` has no `ibmi-mcp-server` service, `~/.ibmi` mount, or `/secrets` mount. `Dockerfile.mcp`, `Dockerfile.mcp-tools`, `scripts/entrypoint.mcp.sh`, and `scripts/generate_mcp_keys.sh` are deleted. The API image contains no Node.js and no `ibmi` binary.
- **Credentials.** The API reads no IBM i host, user, or password from the environment. Each tool call runs on a stored connection: the one bound to the calling agent's profile slot (`ixora agents bind`), or, when no binding fills the slot, the caller's default connection. The default connection applies only to built-in agents and agents the caller applied. With neither, the call fails with `RUNTIME_PROFILE_UNBOUND`. Passwords live in the vault. See [`docs/agent-runtime/`](../agent-runtime/README.md).
- **CLI.** `ixora stack --profile` takes `full` (DB, API, UI) or `headless` (DB, API). The `mcp` profile is renamed `headless`; `--profile mcp` still runs as `headless` and prints a warning. `ixora stack connection` is removed; use `ixora connections`.
- **Execution.** `IBMiToolkit` (`agents/tools/ibmi/toolkit.py`) is an agno `Toolkit`. Its only backend is `MapepireBackend` (`agents/tools/ibmi/backends/mapepire.py`), which uses the wire client in `mapepire/`.
- **YAML tools.** `tools/*.yaml` keep the `ibmi-mcp-server` YAML format, and `uv run python parse_mcp_tools.py` still compiles them to `tools/toolsets.json`. The API binds and runs the statements in-process. It enforces `enum`, `min`/`max`, `minLength`/`maxLength`, `pattern`, and `itemType`, and expands arrays to `IN (?, ?, ?)`. `enabled: false` hides a tool. YAML `sources:` and `source:` keys are ignored.
- **Pools.** The API keeps one pool per connection and credential version (`conn:<id>:v<n>`). A new password, certificate pin, or JDBC option opens a new pool. Pools open on first use. Checkout is LIFO, so sequential calls reuse one warm job. A background sweeper closes jobs idle longer than `MAPEPIRE_POOL_IDLE_TIMEOUT_SECONDS` and keeps `MAPEPIRE_POOL_MIN_IDLE` open per pool. Past `MAPEPIRE_MAX_POOLS`, the least-recently-used idle pool is evicted. Shutdown drains every pool. Pools live in process memory, so the API runs one uvicorn worker.
- **Read-only floor.** Each connection's JDBC options apply to every job it opens. The default, `access=read call`, makes the JDBC driver refuse writes (SQLSTATE 42505). A lexical gate runs first on `validate_and_run_sql`, `run_sql`, and bound YAML statements. It requires:
  - a first token of `SELECT`, `WITH`, or `VALUES` (or `CALL` on a `read call` connection)
  - a single statement
  - no `FINAL TABLE`, `NEW TABLE`, or `OLD TABLE (...)` data-change reference
  - at most 10 000 characters

  The data-change check is needed because the driver treats `SELECT ... FROM FINAL TABLE (INSERT ...)` as a query and runs the INSERT under `access=read call`. A connection with `access=all` opens writes and turns the lexical gate off. HITL confirmation on `validate_and_run_sql`, `run_cl`, and `run_write_tool` still applies.
- **Toolkit name.** Built-in agents and stored agents share one toolkit name, `ibmi` (`IBMI_TOOLKIT_NAME` in `agents/tools/ibmi_studio_shared.py`). The `ibmi-cli` name is gone.
- **Toolkit methods.** New: `list_related(schema, table, object_type="")`, backed by `SYSTOOLS.RELATED_OBJECTS`. `describe` checks `object_type` against the 15 types `QSYS2.GENERATE_SQL` accepts.
- **Error codes.** `RUNTIME_MCP_*`, `RUNTIME_CLI_*`, `RUNTIME_EXIT_CODE`, and `ENVELOPE_*` are gone. The `RUNTIME_*` codes are `RUNTIME_PROFILE_UNBOUND`, `RUNTIME_CONNECTION_UNAVAILABLE`, `RUNTIME_MAPEPIRE_UNREACHABLE`, `RUNTIME_MAPEPIRE_TIMEOUT`, `RUNTIME_MAPEPIRE_AUTH_FAILED`, `RUNTIME_TOOL_NOT_FOUND`, and `RUNTIME_CL_COMMAND_FAILED`. `PREFLIGHT_*` and `SQL_ERROR` remain. `ixora.source` is `preflight`, `mapepire`, `runtime`, or `python`. Meanings: [`agents/tools/ibmi/README.md`](../../agents/tools/ibmi/README.md).
- **Tests.** New `tests/live` tier: `@pytest.mark.requires_ibmi`, run with `make test-live`. It needs `DB2i_HOST`, `DB2i_USER`, and `DB2i_PASS` (and `DB2_PORT` when the daemon is not on 8076) in the test environment and skips without them. The API does not read these variables. The `requires_mcp` marker is gone.

## Environment variables

| Status | Variables |
|---|---|
| Kept | `MCP_TOOL_TIMEOUT_SECONDS` (default 30): now the per-request Mapepire deadline; the name is historical |
| New | `MAPEPIRE_POOL_MAX_SIZE` (8), `MAPEPIRE_POOL_MIN_IDLE` (1), `MAPEPIRE_POOL_IDLE_TIMEOUT_SECONDS` (300), `MAPEPIRE_MAX_POOLS` (32), `IBMI_MAX_ROWS` (1000) |
| Removed: IBM i sign-on | `DB2i_HOST`, `DB2i_USER`, `DB2i_PASS`, `DB2_PORT`, `DB2i_JDBC_OPTIONS`, `IBMI_SYSTEM`, `IBMI_HOST`, `IBMI_USER`, `IBMI_PASS` |
| Removed: per-user connection store | `MCP_AUTH_MODE`, `AUTH_ENCRYPTION_KEY` (the vault key file, `IXORA_VAULT_KEY_FILE`, replaces it) |
| Removed: MCP server | `MCP_URL`, `MCP_UPSTREAM_URL`, `MCP_SERVER_VERSION`, `MCP_POOL_QUERY_TIMEOUT_MS`, `IBMI_HTTP_AUTH_ENABLED`, `IBMI_AUTH_*`, `IBMI_ENABLE_EXECUTE_SQL` |
| Removed: CLI backend | `IBMI_CLI`, `IBMI_CLI_TIMEOUT`, `IBMI_TOOLKIT_BACKEND` |

Full reference: [`docs/config.md`](../config.md#ibm-i-mapepire).

## What to do

1. Delete the removed variables from `.env`. The API ignores them.
2. Add an IBM i connection. The first connection you add becomes your default, and built-in agents run on it.

   ```bash
   ixora connections add --host acmedev.example.com --user DEVUSER
   ```

3. Bind a connection to an agent so the agent runs on it for every user and for schedules. Schedules run on bindings only, never on a default connection. The agent's owner or an admin binds it (built-in agents: admin only), and only with a connection they own.

   ```bash
   ixora agents bind ibmi-agent devuser@acmedev
   ```

4. To allow writes on a connection, set its JDBC access to `all`. This replaces `IBMI_ENABLE_EXECUTE_SQL` and `DB2i_JDBC_OPTIONS=access=all`, and turns off the lexical gate.

   ```bash
   ixora connections update devuser@acmedev --option access=all
   ```
