# Authentication

Ixora supports two authentication layers that can be used independently or together:

1. **API Key Auth** — Protects the AgentOS API with bearer tokens
2. **Multi-User IBM i Auth** — Each user brings their own IBM i credentials

Both are **off by default**. For local agent development, no auth configuration is needed — just leave `AUTH_ENABLED` unset (or `false`) and agents open IBM i jobs with the shared `DB2i_*` credentials in `.env`.

## Turning Auth On and Off

| Variable | Default | Effect |
|----------|---------|--------|
| `AUTH_ENABLED` | `false` | When `false`, all API requests pass through without authentication |
| `MCP_AUTH_MODE` | `none` | When `none`, agents use the shared `DB2i_*` credentials from `.env` (single-user). When `ibmi`, each request runs against the caller's registered connection. The name is historical; there is no MCP hop. |

To enable everything: set `AUTH_ENABLED=true` and `MCP_AUTH_MODE=ibmi`.
To disable everything: unset both (or set to `false` / `none`).

`AUTH_ENABLED=true` is a prerequisite for `MCP_AUTH_MODE=ibmi` — multi-user auth requires API key auth to identify callers.

## Quick Start

The fastest path to a fully configured multi-user setup:

```bash
# 1. Generate AUTH_ENCRYPTION_KEY + AUTH_MASTER_KEY and update .env
uv run setup-auth

# 2. Start services with auth enabled (add --profile auth for system-ui)
docker compose -f compose.yaml -f compose.auth.yaml up -d

# 3. Register your first IBM i connection
uv run connections create \
    --name "my-system" \
    --host my-ibmi.example.com \
    --user MYUSER \
    --default

# 4. Test it (opens the connection's IBM i job and runs SELECT 1 FROM SYSIBM.SYSDUMMY1)
uv run connections test <connection-id>
```

## How a request reaches the IBM i

In `ibmi` mode the middleware resolves the caller's connection (`X-System-Connection: <name|uuid>`, else the key's default), decrypts its credentials with `AUTH_ENCRYPTION_KEY`, and sets the `mcp_ibmi_credentials` / `mcp_connection_id` context variables. The in-process Mapepire backend (`agents/tools/ibmi/backends/mapepire.py`) reads them on every tool call and opens, or reuses from a pool keyed by connection id, that user's own IBM i job. Nothing is minted or exchanged; credentials never leave the API process.

The response carries `X-MCP-Auth-Status`: `ok`, `no-connection` (key has no default and none was selected), `credential-error` (row could not be decrypted), or `invalid-connection` (header names a connection the key does not own).

## Per-System Memory & Learning Isolation

When `MCP_AUTH_MODE=ibmi`, a single deployment can hold many IBM i connection profiles and isolate agent memory and learnings per system.

- **Selecting a connection per request.** Send `X-System-Connection: <name|uuid>` on `agents run` / `teams run` to route that request to a specific connection (resolved in `middleware.py::_resolve_mcp_connection`). This is distinct from the `ixora` CLI's `--instance`, which selects the AgentOS *instance*.
- **Scope key.** Each connection carries an optional `system_connections.memory_namespace`. The global `IXORA_MEMORY_SCOPE` (`per_system` default, or `shared`) sets the fallback. Per request:
  `scope_key = memory_namespace OR ("system:<connection_id>" if per_system else "ibmi")`.
  So a null namespace isolates by connection id; the same `memory_namespace` on two profiles makes them share one brain; `IXORA_MEMORY_SCOPE=shared` puts everyone back on the legacy `"ibmi"` namespace.
- **Two isolation axes.**
  - *Learnings* partition by the `agno_learnings.namespace` column — `learning/factory.py::resolve_namespace()` reads the scope key from a contextvar (see [Learning](../docs/learning.md#per-system-namespace-resolution)).
  - *Agentic memory / sessions* (`agno_memories`) have no namespace column, so in `per_system` mode the middleware folds `request.state.user_id` to `"<api_key_id>:<scope_key>"`. No schema change.
- **Sessions accept runs only from the identity that created them.** Since agno 3.0, agno's own REST run routes call `assert_session_writable`: if the session row's `user_id` differs from the caller's, the run returns **404 `Session not found`** rather than executing. agno's built-in MCP run tools enforce the same rule, but re-raise the refusal as a plain tool error rather than a 404. **Ixora's own async MCP kickoff tools are a known exception** — `run_agent_async` / `run_team_async` (`app/mcp_async/tools.py`) are registered as *custom* tools, which agno wraps only with `_inject_user_id`, so they take a client-supplied `session_id` and do not yet enforce ownership (tracked as #227). Because the folded `user_id` above *is* the session owner, this applies on two levels:
  - A session started by one API key refuses runs from any other key.
  - In `per_system` mode, a session started on one connection refuses runs sent with a different `X-System-Connection` — the same key on a different system is a different owner, so switching connections pins earlier sessions read-only.

  A key with the `admin` scope bypasses the check (the middleware stamps `request.state.admin_scope = "admin"`, which is what agno's `caller_is_admin` reads), and a session with `user_id IS NULL` — every `AUTH_ENABLED=false` session — is shared and accepts anyone. This is *not* gated on agno's user-isolation flag: it applies to every `AUTH_ENABLED` deployment. Reads are unaffected, so session listings still show sessions that will then refuse a run. Reusing another owner's session id (`ixora agents run --session-id ...`, or a UI that re-sends one) surfaces as a bare `Session not found`; start a new session instead. Pinned by `tests/integration/test_session_ownership.py`; agno 2.8.5 accepted these runs and silently dropped the session write.

### Scheduled Runs

`IXORA_SCHEDULER=true` works under `AUTH_ENABLED=true`. agno's scheduler executor fires a schedule by POSTing this server's own run endpoint over loopback, authenticating with an internal service token the app stamps on itself at startup (`app.state.internal_service_token`, a fresh random value per process). `APIKeyAuthMiddleware` accepts that token ahead of the API-key lookup and admits the call as agno's `__scheduler__` principal with agno's `INTERNAL_SERVICE_SCOPES` (`agents:run`, `teams:run`, `workflows:run` and the matching `:read` scopes — never `admin` or `schedules:write`). The sentinel identifies the *caller*; the run is attributed to the schedule's owner: the executor forwards the creating key's `user_id` (`<api_key_id>`, or the folded `<api_key_id>:<scope_key>`) as a form field plus the `X-Schedule-Owner` header, and agno's run routes keep that form value only while `request.state.user_id` is the sentinel — so the middleware never folds it.

**A schedule fires only while the key that created it is still valid.** Before admitting the loopback call, the middleware looks the owner key up by id and applies the rule `verify_key` applies to an interactive bearer — the key must exist, be active, not revoked and not expired — in every `MCP_AUTH_MODE`. A failing owner is refused with 401 `Schedule owner API key <id> is revoked|expired|inactive|unknown` (API log: `auth_failure reason=schedule_owner_<reason>`) before any connection is looked up, and the executor records that run as `failed` / 401 with the same detail. Revoking a key is the kill switch for its schedules, not a cleanup: the schedule stays in place and fails on every tick until an operator deletes it or recreates it under a live key. Rotating a key revokes the old id, so schedules created under it stop too.

In `MCP_AUTH_MODE=ibmi` the middleware also resolves the IBM i connection for the fired run from `X-Schedule-Owner`: a `system:<connection_id>` scope selects the connection the schedule was created on; any other value (bare key id, or an explicit `memory_namespace`) uses that key's default connection. A schedule whose pinned connection no longer exists fails with 400 `Connection not found`, recorded on the schedule run; an unowned schedule, or one created with the legacy `OS_SECURITY_KEY`, runs with `X-MCP-Auth-Status: no-connection`.

### Single-User Local Bootstrap

For a one-person local setup, set `IXORA_LOCAL_SINGLE_USER=true` and `AUTH_MASTER_KEY=<key>`; `service.py::bootstrap_local_user` seeds one admin key named `local`. This is wired in `compose.auth.yaml`:

```bash
docker compose -f compose.yaml -f compose.auth.yaml up -d
```

### Managing Connection Namespaces

`memory_namespace` is part of the `/auth/connections` create/update/response payloads and the admin CLI:

```bash
uv run connections create --name prod --host ... --user ... --memory-namespace shared-prod
uv run connections update <id> --memory-namespace shared-prod
```

### Built / Studio Agents

Built and Studio agents run their IBM i tools through the same in-process Mapepire backend as the core agents (one toolkit identity, `ibmi`): in `ibmi` mode it opens the selected connection's job from the request context variables. An agent built with learning (`enable_learning` / `learning_name` on create or edit, or `options: {enable_learning: true}` in a manifest) references the same shared `ixora` machine the core agents use, so its **learnings and user memory partition per system** through `resolve_namespace()` exactly like theirs — see [docs/learning.md](../docs/learning.md). Agents saved under the old `ibmi-cli` toolkit name must be re-saved (`ixora agents apply`) so their tools rehydrate under `ibmi`.

### Back-Compat & Migration

Default `none` mode is unchanged: no contextvars are set, `user_id` is not folded, and the namespace stays `"ibmi"`. The `memory_namespace` column is additive (NULL default). **Migration warning:** flipping a live deployment from `shared` to `per_system` changes the effective `user_id` format, orphaning memories/sessions stored under the old key. Since agno 3.0 those sessions are not merely orphaned — a run into one returns 404 `Session not found` (see the ownership rule above).

## Agno 2.8 Surfaces

Agno 2.8 auto-adds two REST surfaces and tightens `/mcp` auth:

- `GET /info` (agnoctl / `agno connect` discovery — reports agno version, MCP
  path, auth mode). Deliberately **not** in `EXEMPT_PATHS`: it leaks version
  and auth topology, so on `AUTH_ENABLED` deployments discovery requires an
  API key.
- `/service-accounts` (agno PAT minting). Mint is 401-gated by agno even on
  open instances; on `AUTH_ENABLED` deployments ixora's middleware fronts it
  and rejects `agno_pat_` bearers.
- `/mcp` now honors the same bearer credentials as the REST routes. With
  `OS_SECURITY_KEY` set and `AUTH_ENABLED=false`, MCP clients must send
  `Authorization: Bearer <OS_SECURITY_KEY>`. When ixora owns auth
  (`AUTH_ENABLED=true`), `app/factory.py` suppresses agno's own
  `OS_SECURITY_KEY`-triggered AuthMiddleware (it would 401 every `ixr_` key)
  and `APIKeyAuthMiddleware` remains the single enforcement layer, including
  the legacy `OS_SECURITY_KEY` fallback.

## Documentation

| Document | Description |
|----------|-------------|
| [Auth Spec](docs/AUTH_SPEC.md) | Complete technical specification — encryption at rest, request lifecycle, tenant isolation |
| [API Keys](docs/api-keys.md) | Key format, lifecycle, scopes, CLI, and REST API |
| [Multi-User Auth](docs/multi-user-auth.md) | IBM i connection management, credential flow, architecture |
| [Environment Variables](docs/env-reference.md) | Complete reference for all auth-related env vars |
| [Security](docs/security.md) | Credential storage, tenant isolation, encryption details |

## Module Structure

| File | Purpose |
|------|---------|
| `service.py` | API key generation, SHA-256 hashing, CRUD, bootstrap |
| `middleware.py` | Starlette middleware — token validation, rate limiting, per-request IBM i connection resolution |
| `router.py` | `/auth/keys` management endpoints |
| `connections.py` | `system_connections` table CRUD |
| `connections_router.py` | `/auth/connections` REST API |
| `connections_cli.py` | `uv run connections` admin CLI |
| `cli.py` | `uv run apikeys` admin CLI |
| `dependencies.py` | `require_scope()` and `require_auth()` FastAPI dependencies |
| `encryption.py` | Fernet encryption for credentials at rest |
| `context.py` | Per-request context variables (`mcp_ibmi_credentials`, `mcp_connection_id`, `mcp_memory_namespace`, `current_api_key_id`) |
| `rate_limit.py` | In-memory sliding-window rate limiter |
