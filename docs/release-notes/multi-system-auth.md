# Per-system IBM i memory & learning isolation (`MCP_AUTH_MODE=ibmi`)

_2026-06-26_

A single `ibmi`-mode AgentOS deployment can now hold N IBM i connection profiles and route each `agents run` / `teams run` to a chosen profile via the `X-System-Connection: <name|uuid>` header, with agent memory and learnings isolated per system by default.

## Highlights

- **Per-request routing** via `X-System-Connection` (resolved in `auth/middleware.py::_resolve_mcp_connection`), distinct from the CLI's `--system` (which picks the AgentOS instance).
- **Scope key** `memory_namespace OR ("system:<connection_id>" if per_system else "ibmi")`, controlled by the new nullable `system_connections.memory_namespace` column and the global `IXORA_MEMORY_SCOPE ∈ {per_system (default), shared}`.
- **Learnings** partition by `agno_learnings.namespace` (`resolve_namespace()` + the `IxoraLearningMachine` subclass); **agentic memory / sessions** isolate by folding `request.state.user_id = "<api_key_id>:<scope_key>"` (no schema change).
- **Single-user local bootstrap:** `IXORA_LOCAL_SINGLE_USER=true` + `AUTH_MASTER_KEY` seeds one `local` admin key (`auth/service.py::bootstrap_local_user`, wired in `compose.auth.yaml`). Bring up: `docker compose -f compose.yaml -f compose.auth.yaml up -d`.
- **Connection management:** `memory_namespace` added to `/auth/connections` create/update/response and `uv run connections create|update --memory-namespace`.
- **Built / Studio agents** route IBM i tools through the connection-aware CLI execution backend (selected creds injected as `DB2i_HOST/USER/PASS`, `--system` skipped); their memory is isolated per system. Per-system learning for built agents landed later: they opt into the shared, registry-declared `ixora` machine (`enable_learning`), see `docs/learning.md`.

## Known limitations

- **Port 8076 only (v1).** The bundled `ibmi` CLI's legacy-env path hardcodes port 8076, so a routed connection on another port won't work until the upstream `@ibm/ibmi-cli` `DB2_PORT` patch lands.
- **No competing connection source.** For built-agent routing, the deployment must not mount `~/.ibmi` with a default system and must not set `IBMI_SYSTEM` (both outrank `DB2i_*`). The CLI-generated `ibmi`-mode compose omits these; the backend also drops `IBMI_SYSTEM` when routing.

## Back-compat & migration

Default `none` mode is byte-for-byte unchanged (no contextvars set, `user_id` unfolded, namespace `"ibmi"`); the new column is NULL-default/additive. **Migration warning:** flipping a live deployment from `shared` to `per_system` changes the effective `user_id` format and orphans prior memories/sessions stored under the old key.
