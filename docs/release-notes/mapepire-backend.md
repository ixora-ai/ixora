# In-process Mapepire execution (the MCP hop is gone)

_2026-09-21_

The AgentOS API now runs every IBM i tool call itself, over the Mapepire WebSocket protocol (port 8076 on the IBM i). The separate `ibmi-mcp-server` container and the bundled `ibmi` CLI subprocess backend are removed. Nothing changes in what agents can do; what changes is the stack shape, the env surface, and one toolkit name.

## What changed

- **Stack:** `carbon-ui (:3000) → agentos-api (:8000) → IBM i (Mapepire :8076)`, with `agentos-db` behind the API. `docker compose up -d` starts three services. `compose.yaml` no longer has `ibmi-mcp-server`, a `~/.ibmi` mount, or a `/secrets` mount. `Dockerfile.mcp`, `Dockerfile.mcp-tools`, `scripts/entrypoint.mcp.sh`, and `scripts/generate_mcp_keys.sh` are deleted; the API image no longer contains node or the `ibmi` binary.
- **Execution:** `IBMiToolkit` (`agents/tools/ibmi/toolkit.py`) is an agno `Toolkit`; its only backend is `MapepireBackend` (`agents/tools/ibmi/backends/mapepire.py`) over the client in `mapepire/`. `tools/*.yaml` stay in the `ibmi-mcp-server` YAML format and `parse_mcp_tools.py` still compiles them to `tools/toolsets.json`; the API binds and runs them in-process, enforcing parameter constraints (`enum`, `min`/`max`, `minLength`/`maxLength`, `pattern`, `itemType`, arrays → `IN (?, ?, ?)`). YAML `sources:` / `source:` are ignored; `enabled: false` hides a tool.
- **Pools:** one pool per credential (per connection id in `ibmi` auth mode); the stack connection's pool is warmed in the background at boot (`MAPEPIRE_POOL_MIN_IDLE` jobs); checkout is LIFO so sequential traffic stays on one hot job; idle jobs beyond `MIN_IDLE` are closed by a background sweeper; a bounded registry with LRU eviction; all drained on shutdown. Pools live in process memory, so the API runs a single uvicorn worker.
- **Read-only floor:** `DB2i_JDBC_OPTIONS` (default `access=read call`) is applied by the API to every IBM i job; the JDBC driver refuses writes (SQLSTATE 42505). Ahead of that, a lexical gate (`SELECT`/`WITH`/`VALUES` first token, single statement, no `FINAL`/`NEW`/`OLD TABLE (...)` data-change reference, at most 10 000 characters) runs on `run_sql` / `validate_and_run_sql` and on bound YAML statements. The data-change check matters: the JDBC driver treats `SELECT ... FROM FINAL TABLE (INSERT ...)` as a query and lets the write through under `access=read call`. If `DB2i_JDBC_OPTIONS` omits `access`, `access=read call` is added. `DB2i_JDBC_OPTIONS=access=all` opens writes and disables the lexical gate; HITL confirmation remains.
- **Multi-user auth:** `MCP_AUTH_MODE=ibmi` keeps its name. The middleware no longer mints a token; it decrypts the caller's `system_connections` row into the `mcp_ibmi_credentials` / `mcp_connection_id` context variables and the backend opens that user's job. `POST /auth/connections/{id}/test` now opens the row's IBM i job and runs `SELECT 1 FROM SYSIBM.SYSDUMMY1`. `X-MCP-Auth-Status` values are `ok | no-connection | credential-error | invalid-connection` (`auth-failed` is gone). `uv run setup-auth` generates only `AUTH_ENCRYPTION_KEY` + `AUTH_MASTER_KEY`.
- **Toolkit identity:** static agents and DB-rehydrated builder agents share one toolkit name, `ibmi` (`IBMI_TOOLKIT_NAME`). The old `ibmi-cli` name is gone.
- **Toolkit surface:** new `list_related(schema, table, object_type="")` (`SYSTOOLS.RELATED_OBJECTS`); `describe` validates `object_type` against `GENERATE_SQL`'s 15 types. Error codes `RUNTIME_MCP_*`, `RUNTIME_CLI_*`, `RUNTIME_EXIT_CODE`, `ENVELOPE_*` are gone; `RUNTIME_MAPEPIRE_UNREACHABLE`, `RUNTIME_MAPEPIRE_TIMEOUT`, `RUNTIME_MAPEPIRE_AUTH_FAILED`, `RUNTIME_TOOL_NOT_FOUND`, `RUNTIME_CL_COMMAND_FAILED`, `PREFLIGHT_*`, `SQL_ERROR` remain. `ixora.source` is one of `preflight | mapepire | runtime | python`.
- **Tests:** new `tests/live` tier (`@pytest.mark.requires_ibmi`, needs `DB2i_HOST/USER/PASS`, auto-skips; `make test-live`). The `requires_mcp` marker is gone.

## Env surface

Kept: `DB2i_HOST`, `DB2i_USER`, `DB2i_PASS`, `DB2_PORT` (8076), `DB2i_JDBC_OPTIONS` (now read by the API), `MCP_AUTH_MODE` (`none` | `ibmi`), `AUTH_ENCRYPTION_KEY`, `MCP_TOOL_TIMEOUT_SECONDS` (30, now the per-request Mapepire deadline).

New: `MAPEPIRE_POOL_MAX_SIZE` (8), `MAPEPIRE_POOL_MIN_IDLE` (1), `MAPEPIRE_POOL_IDLE_TIMEOUT_SECONDS` (300), `MAPEPIRE_MAX_POOLS` (32), `IBMI_MAX_ROWS` (1000).

Removed (delete from `.env`, `.env.railway`, and any compose overrides): `MCP_URL`, `MCP_UPSTREAM_URL`, `MCP_SERVER_VERSION`, `MCP_POOL_QUERY_TIMEOUT_MS`, `IBMI_HTTP_AUTH_ENABLED`, `IBMI_AUTH_KEY_ID`, `IBMI_AUTH_PRIVATE_KEY_PATH`, `IBMI_AUTH_PUBLIC_KEY_PATH`, `IBMI_AUTH_*_B64`, `IBMI_AUTH_ALLOW_HTTP`, `IBMI_AUTH_TOKEN_EXPIRY_SECONDS`, `IBMI_AUTH_MAX_CONCURRENT_SESSIONS`, `IBMI_SYSTEM`, `IBMI_HOST` / `IBMI_USER` / `IBMI_PASS`, `IBMI_CLI`, `IBMI_CLI_TIMEOUT`, `IBMI_TOOLKIT_BACKEND`, `IBMI_ENABLE_EXECUTE_SQL`. Full reference: [`docs/config.md`](../config.md#ibm-i-mapepire).

## What to do

1. **Remove the dead env vars** listed above. None are read any more; leaving them is harmless but misleading.
2. **Local Docker:** `docker compose up -d` now starts three services. The `secrets/` directory and `~/.ibmi` are no longer mounted; keep `DB2i_HOST/USER/PASS` in `.env`.
3. **Re-save builder agents.** Any agent stored under the old `ibmi-cli` toolkit name 422s on load until re-saved: `ixora agents apply <manifest>`.
4. **Railway (internal):** `railway_up.sh` / `railway_multi_up.sh` no longer create `ibmi-mcp-server`; `DB2i_*` go on the `ixora` service. Delete the leftover `ibmi-mcp-server` service in an existing project. `railway_env.sh` / `railway_redeploy.sh` no longer accept `mcp`.
5. **ixora CLI users:** run `ixora stack upgrade` once the companion CLI release ships; until then an existing CLI-managed stack keeps working on its pinned images.
6. **Writes:** if a stack relied on the MCP server's `IBMI_ENABLE_EXECUTE_SQL`, the equivalent is now `DB2i_JDBC_OPTIONS=access=all` (which also disables the toolkit's statement gates).
