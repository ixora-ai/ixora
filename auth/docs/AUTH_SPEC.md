# Ixora Authentication Specification

> Technical specification for the Ixora authentication and authorization system.
> Covers API key management, multi-user IBM i credential flow, cryptographic design,
> tenant isolation, and multi-system agent orchestration.

---

## Table of Contents

1. [Overview](#1-overview)
2. [Design Principles](#2-design-principles)
3. [API Key Authentication](#3-api-key-authentication)
4. [Multi-User IBM i Authentication](#4-multi-user-ibm-i-authentication)
5. [Cryptographic Design](#5-cryptographic-design)
6. [Tenant Isolation Model](#6-tenant-isolation-model)
7. [Request Lifecycle](#7-request-lifecycle)
8. [Multi-System Agent Orchestration](#8-multi-system-agent-orchestration)
9. [Rate Limiting](#9-rate-limiting)
10. [Database Schema](#10-database-schema)
11. [API Reference](#11-api-reference)
12. [Configuration Reference](#12-configuration-reference)

---

## 1. Overview

Ixora uses a two-layer authentication architecture:

| Layer | Purpose | Toggle |
|-------|---------|--------|
| **API Key Auth** | Identifies and authorizes callers to the AgentOS API | `AUTH_ENABLED=true` |
| **Multi-User IBM i Auth** | Maps each API key holder to their own IBM i system credentials | `MCP_AUTH_MODE=ibmi` |

Both layers are **off by default**. They can be used independently or together. Multi-user IBM i auth requires API key auth as a prerequisite — the system needs to identify the caller before it can resolve their IBM i connection.

When both layers are disabled, agents connect to the MCP server using shared credentials (`DB2i_HOST`, `DB2i_USER`, `DB2i_PASS`) from the environment. No connection management, no per-user isolation, no token exchange.

### System Context

```
                                ┌──────────────┐
                                │  carbon-ui   │
                                │  system-ui   │
                                └──────┬───────┘
                                       │ Authorization: Bearer ixr_...
                                       ▼
┌───────────────────────────────────────────────────────────────────┐
│                        AgentOS API (FastAPI)                      │
│                                                                   │
│  ┌─────────────────┐  ┌──────────────┐  ┌──────────────────────┐ │
│  │ APIKeyAuth      │→ │ MCP Connection│→ │ Agent / Team         │ │
│  │ Middleware       │  │ Resolution   │  │ Execution            │ │
│  └─────────────────┘  └──────────────┘  └──────────┬───────────┘ │
│                                                     │             │
└─────────────────────────────────────────────────────┼─────────────┘
                                                      │ Bearer <mcp-token>
                                                      ▼
                                               ┌──────────────┐
                                               │ IBM i MCP    │
                                               │ Server       │
                                               │ (Node.js)    │
                                               └──────────────┘
```

---

## 2. Design Principles

**Zero-impact default.** Auth adds no overhead when disabled. No middleware checks, no database tables created, no services initialized. The code paths are identical to pre-auth behavior.

**Credentials never leave the boundary they're needed in.** IBM i passwords are encrypted at rest in PostgreSQL, decrypted only in memory during MCP token acquisition, and immediately discarded. MCP tokens are cached; passwords are not.

**Server-side authority.** All authorization decisions are made server-side. Client applications (carbon-ui, system-ui) are convenience layers — they cannot bypass server-side enforcement. Tenant scoping is derived from the authenticated request, never from client-supplied user identity.

**Fail closed.** If the auth service fails to initialize, the middleware rejects all requests. If a connection cannot be resolved, the request proceeds without MCP credentials and agents receive an unauthenticated tool context. Status is surfaced to the client via the `X-MCP-Auth-Status` response header.

---

## 3. API Key Authentication

### 3.1 Key Format

Keys use the prefix `ixr_` followed by 32 bytes of `secrets.token_urlsafe` output (~43 URL-safe base64 characters):

```
ixr_A7bC9dEfGhIjKlMnOpQrStUvWxYz0123456789-_ab
└──┘└──────────────────────────────────────────┘
prefix              256-bit random
```

The plaintext key is returned **exactly once** at creation time. Only the SHA-256 hash is stored in the `api_keys` table. A 12-character prefix is stored separately for identification in logs and admin listings.

### 3.2 Key Verification

```
Client sends: Authorization: Bearer ixr_<token>
                                        │
                                        ▼
                              SHA-256(full key string)
                                        │
                                        ▼
                            SELECT FROM api_keys WHERE key_hash = ?
                                        │
                                        ▼
                              Check: is_active = TRUE
                              Check: revoked_at IS NULL
                              Check: expires_at IS NULL OR > now()
                                        │
                                        ▼
                              Set request.state.auth_key
                              Set request.state.scopes
                              Set current_api_key_id contextvar
```

The hash-then-lookup pattern means key verification is a single indexed query. There is no timing side-channel from the database lookup because the hash is computed before the query. For the legacy `OS_SECURITY_KEY` fallback, `hmac.compare_digest` provides constant-time comparison.

### 3.3 Scopes

| Scope | Grants |
|-------|--------|
| `admin` | Full access — bypasses all scope checks |
| `agents:run` | Execute agents |
| `teams:run` | Execute teams |
| `workflows:run` | Execute workflows |

Keys created without explicit scopes receive `["agents:run", "teams:run", "workflows:run"]`. The `admin` scope is only assigned to the master key (bootstrapped from `AUTH_MASTER_KEY` on first boot) or explicitly granted at key creation.

Scope enforcement is implemented as FastAPI dependencies (`require_scope`, `require_auth`) that inspect `request.state.scopes` set by the middleware. `admin` scope bypasses all individual scope checks.

AgentOS runs its own admin gates off a separate name — `agent_os:admin` by default, which no `ixr_` key carries. The middleware therefore also stamps `request.state.admin_scope = "admin"` on every authenticated request, telling AgentOS to read ixora's `admin` scope as its admin scope. That is what makes an admin key an admin for the `/queue/*` operator routes and for the session-ownership bypass in §6.

### 3.4 Key Lifecycle

| Operation | Effect |
|-----------|--------|
| **Create** | Generates key, stores SHA-256 hash, returns plaintext once |
| **Revoke** | Sets `revoked_at` timestamp, `is_active = FALSE` — immediate and permanent; schedules the key created stop firing (see `auth/README.md` → Scheduled Runs) |
| **Rotate** | Revokes old key, creates new key with same name and scopes — atomic |
| **Expire** | Keys with `expires_at` in the past are rejected at verification time |

`last_used_at` is updated on each successful verification (fire-and-forget — failure does not block auth).

### 3.5 Bootstrap

On first boot, if `AUTH_MASTER_KEY` is set, the middleware registers it as an admin key with scopes `["admin", "agents:run", "teams:run", "workflows:run"]`. If the key's hash already exists in the database, bootstrap is skipped. This enables zero-touch deployment: set the env var once and the system self-configures.

### 3.6 Legacy Fallback

For backwards compatibility, `OS_SECURITY_KEY` is supported as a single shared token. When both API key auth and `OS_SECURITY_KEY` are configured, API key lookup runs first. The legacy key grants full scopes (`admin` + all run scopes) and sets `user_id = "__legacy__"` — it cannot be used for multi-user IBM i auth.

### 3.7 Exempt Paths

These paths never require authentication:

```
/health  /healthz  /status  /docs  /redoc  /openapi.json  /favicon.ico
```

`OPTIONS` requests (CORS preflight) are also exempt.

---

## 4. Multi-User IBM i Authentication

When `MCP_AUTH_MODE=ibmi`, each API key holder registers their own IBM i system connections. The middleware resolves the caller's connection on each request and acquires an MCP Bearer token using encrypted credential exchange with the MCP server.

### 4.1 Connection Model

A **connection** represents a registered IBM i system endpoint tied to an API key:

```
Connection {
    id:             UUID (server-generated)
    api_key_id:     UUID (from authenticated request — never client-supplied)
    name:           string (human-readable label, unique per API key)
    host:           string (IBM i hostname or IP)
    port:           int (Mapepire port, default 8076)
    ibmi_user:      encrypted string (IBM i user profile)
    ibmi_password:  encrypted string (IBM i password)
    is_default:     boolean (one default per API key)
    is_active:      boolean
    last_connected: timestamp (throttled to 5-minute intervals)
}
```

Each API key can register multiple connections (different systems or different profiles on the same system). One connection is marked as the default.

### 4.2 Connection Selection

The middleware selects a connection for each request:

1. If the `X-System-Connection` header is present:
   - Try parsing as UUID → look up by ID (scoped to caller's API key)
   - If not a valid UUID → look up by name (scoped to caller's API key)
   - If not found → return `400` with `x_mcp_auth_status: invalid-connection`
2. If no header → use the caller's default connection
3. If no default → proceed with `mcp_auth_status: no-connection` (agents run without MCP tools)

### 4.3 MCP Token Acquisition

Once a connection is selected, the middleware:

1. Decrypts the stored credentials (Fernet)
2. Checks the token cache for a valid, non-near-expiry token
3. If cache miss or near-expiry: executes the RSA+AES-256-GCM credential exchange (see [Section 5.2](#52-mcp-credential-exchange-rsaaes-256-gcm))
4. Caches the resulting MCP Bearer token
5. Sets `mcp_auth_token` and `mcp_connection_id` context variables

### 4.4 Token Injection into Agents

There are two mechanisms for injecting MCP tokens into agent tool calls, used in different contexts:

**Standard agents (single-system, per-request):**

The `ixora_tools()` factory returns a `LazyMCPTools` instance when `MCP_AUTH_MODE=ibmi`. At agent registration time (startup), no auth token exists, so `LazyMCPTools` registers tool name stubs. When the agent runs (inside a request with an active auth token), `connect()` reads the `mcp_auth_token` contextvar via `header_provider`, establishes the real MCP connection, and replaces stubs with fully-typed tool implementations.

```
Startup:   LazyMCPTools.connect() → no token → register stubs
Request:   LazyMCPTools.connect() → token available → real MCP connect
                                                   → stubs replaced with real tools
                                                   → LLM sees correct schemas
```

Key behaviors:
- `refresh_connection=True` ensures a fresh MCP connection per agent run
- `header_provider` reads from the `mcp_auth_token` contextvar (set by middleware)
- Stub entrypoints include a safety-net fallback: if the LLM calls a tool before `connect()` upgrades, the stub tries to connect inline

**Multi-system agents (parallel, pre-acquired tokens):**

For multi-system teams that scan across multiple IBM i systems in parallel, the contextvar pattern breaks down — team coordinators delegate across asyncio tasks, and contextvars don't cross task boundaries. Instead, tokens are pre-acquired at team creation time and baked directly into `MCPTools` via `StreamableHTTPClientParams.headers`. See [Section 8](#8-multi-system-agent-orchestration).

---

## 5. Cryptographic Design

### 5.1 Credentials at Rest (Fernet)

IBM i usernames and passwords are encrypted before storage using [Fernet](https://cryptography.io/en/latest/fernet/) symmetric encryption:

| Property | Value |
|----------|-------|
| Algorithm | AES-128-CBC + HMAC-SHA256 |
| Key | 32-byte base64-encoded (`AUTH_ENCRYPTION_KEY`) |
| Key derivation | None (raw key from env var) |
| Timestamp | Fernet includes a creation timestamp in each token |

Each credential field (`ibmi_user`, `ibmi_password`) is encrypted independently. The encrypted values are URL-safe base64 strings stored in the `system_connections` table.

**Key loss:** If `AUTH_ENCRYPTION_KEY` is changed or lost, all stored credentials become permanently undecryptable. Users must re-register their connections. There is no key rotation mechanism for the encryption key itself.

### 5.2 MCP Credential Exchange (RSA+AES-256-GCM)

Credentials are transmitted to the MCP server using hybrid encryption:

```
AgentOS API                                    MCP Server
     │                                              │
     │  GET /api/v1/auth/public-key                  │
     │──────────────────────────────────────────────→│
     │                                              │
     │  RSA-2048 public key (PEM)                    │
     │←──────────────────────────────────────────────│
     │                                              │
     │  1. Generate random AES-256 key (32 bytes)    │
     │  2. Generate random nonce (12 bytes)          │
     │  3. Encrypt credentials JSON with AES-256-GCM │
     │  4. Wrap AES key with RSA-OAEP (SHA-256)      │
     │                                              │
     │  POST /api/v1/auth                            │
     │  {                                           │
     │    keyId: "ixora",                            │
     │    encryptedSessionKey: base64(RSA(aes_key)), │
     │    iv: base64(nonce),                         │
     │    authTag: base64(gcm_tag),                  │
     │    ciphertext: base64(encrypted_creds)        │
     │  }                                           │
     │──────────────────────────────────────────────→│
     │                                              │
     │  { token: "<mcp-bearer-token>" }              │
     │←──────────────────────────────────────────────│
```

The credentials JSON payload:

```json
{
  "credentials": { "username": "MYUSER", "password": "..." },
  "request": { "host": "ibmi.example.com", "port": 8076 }
}
```

**RSA key caching:** The MCP server's public key is cached for 5 minutes to avoid repeated fetches. The key ID (`IBMI_AUTH_KEY_ID`, default `"ixora"`) identifies which RSA keypair the server should use for decryption.

**AES-GCM detail:** The 16-byte GCM authentication tag is separated from the ciphertext and sent as a distinct field (`authTag`). This matches the MCP server's expected payload format.

### 5.3 API Key Hashing

| Property | Value |
|----------|-------|
| Algorithm | SHA-256 |
| Input | Full key string including `ixr_` prefix |
| Output | 64-character hex digest |
| Storage | `key_hash` column (indexed, unique) |

The prefix is not stripped before hashing — the full `ixr_A7b...` string is the hash input. This is intentional: the prefix is a display convenience, not a structural component.

### 5.4 Legacy Key Comparison

The `OS_SECURITY_KEY` fallback uses `hmac.compare_digest` for constant-time string comparison, preventing timing attacks on the legacy shared token.

---

## 6. Tenant Isolation Model

Tenant isolation is enforced at the data layer. Every query that accesses connection data includes a `WHERE api_key_id = :api_key_id` clause, where `api_key_id` is derived **server-side** from the authenticated request — never from client input.

### Isolation guarantees:

| Operation | Scope |
|-----------|-------|
| List connections | `WHERE api_key_id = :api_key_id` |
| Get connection | `WHERE id = :id AND api_key_id = :api_key_id` |
| Update connection | `WHERE id = :id AND api_key_id = :api_key_id` |
| Delete connection | `WHERE id = :id AND api_key_id = :api_key_id` |
| Get credentials | `WHERE id = :id AND api_key_id = :api_key_id AND is_active = TRUE` |
| Set default | `WHERE api_key_id = :api_key_id` (clear) + `WHERE id = :id AND api_key_id = :api_key_id` (set) |
| Resolve by header | UUID or name lookup, both scoped by `api_key_id` |

The `X-System-Connection` header is resolved through the same scoped queries. A user cannot reference another user's connection by ID or name — the query simply returns no rows.

**Admin exception:** The `GET /auth/connections/admin/all` endpoint (requires `admin` scope) can list connections across all API keys for observability. It returns metadata only — credentials are always redacted.

### Credential redaction:

The `_row_to_dict` helper strips `ibmi_password` from all query results and decrypts `ibmi_user` for display. The encrypted password is **never** returned by any API endpoint.

### Session ownership:

Connection rows are not the only tenant-scoped resource. Since agno 3.0, sessions carry an owner too, and agno's own **run** routes — every REST router, plus agno's built-in MCP run tools — enforce it via `assert_session_writable` (`agno/os/middleware/user_scope.py`):

> A run submitted into an existing session whose `user_id` differs from the caller's returns **404 `Session not found`** — the run does not execute.

The owner is whatever the middleware pinned as `request.state.user_id` when the session was created, so the rule inherits the folding described in §4:

| Session created by | Run submitted by | Result |
|---|---|---|
| key A | key A | allowed |
| key A | key B | 404 `Session not found` |
| key A | any key with `admin` scope | allowed (bypass) |
| key A on connection X (`per_system`) | key A on connection Y | 404 `Session not found` |
| unauthenticated / `AUTH_ENABLED=false` (`user_id IS NULL`) | anyone | allowed (shared session) |

Properties worth stating explicitly:

- **Not gated on agno's user-isolation flag.** `assert_session_writable` ignores it, so the rule holds on every `AUTH_ENABLED` deployment; declining to enable user isolation does not opt out.
- **Ixora's own async MCP kickoff tools do not enforce this yet.** `run_agent_async` / `run_team_async` (`app/mcp_async/tools.py`) are registered on the same `/mcp` mount as *custom* tools via `MCPServerConfig` (`app/factory.py`). agno wraps custom tools only with `_inject_user_id` (`agno/os/mcp.py`) — it does not add an ownership guard, and `session_id` stays a client-visible parameter — so these two tools call `arun(...)` with a caller-supplied `session_id` and never reach `assert_session_writable`. They remain on the pre-3.0 soft behaviour: the session-row write is dropped by `upsert_session`'s `ON CONFLICT` predicate, but the run row still lands under the owner's `session_id` and is replayed as history. Tracked as #227; until it lands, treat the MCP kickoff surface as **not** ownership-enforced.
- **The admin bypass depends on the `admin_scope` stamp.** agno's `caller_is_admin` reads `request.state.admin_scope`, defaulting to `agent_os:admin` — a scope no `ixr_` key carries. The middleware stamps `"admin"` there (§3.3) so ixora admin keys, and the legacy `OS_SECURITY_KEY` identity, satisfy the bypass.
- **Writes only.** Reads stay unscoped: session listing still returns other keys' sessions, so a client can list a session that then refuses a run.
- **Behaviour change from agno 2.8.5**, which accepted such a run and silently dropped the session write, replaying the intruder's turn into the owner's history on the next run. Pinned by `tests/integration/test_session_ownership.py`.

Client-visible symptom: reusing another key's (or another connection's) session id — `ixora agents run --session-id ...`, or a UI that re-sends a stored id — surfaces a bare `Session not found`. The remedy is to start a new session.

---

## 7. Request Lifecycle

Complete request flow with both auth layers enabled:

```
1. Request arrives
2. Path check: exempt path (/health, /docs)? → pass through
3. Method check: OPTIONS? → pass through (CORS preflight)
4. AUTH_ENABLED check: false? → pass through (no auth)
5. Extract Authorization header
   └─ Missing or not "Bearer ..."? → 401
6. Extract token from header
   └─ Empty? → 401
7. Rate limit check (by client IP)
   └─ Exceeded? → 429
8. API key verification (hash + DB lookup)
   ├─ Found + active + not expired + not revoked:
   │   a. Set request.state.authenticated = True
   │   b. Set request.state.auth_key = key metadata
   │   c. Set request.state.scopes = key scopes
   │   d. Set current_api_key_id contextvar
   │   e. Rate limit check (by key ID)
   │      └─ Exceeded? → 429
   │   f. If MCP_AUTH_MODE=ibmi:
   │      ├─ Resolve connection (default or X-System-Connection header)
   │      ├─ Decrypt credentials (Fernet)
   │      ├─ Acquire MCP token (cache or RSA+AES exchange)
   │      ├─ Set mcp_auth_token contextvar
   │      ├─ Set mcp_connection_id contextvar
   │      └─ If invalid-connection → 400
   │   g. → proceed to route handler
   │
   ├─ Not found → try OS_SECURITY_KEY fallback
   │   ├─ Match (constant-time) → set legacy auth state, proceed
   │   └─ No match → 401
   │
   └─ Not found + no legacy key → 401

9. Route handler executes (agent/team/workflow)
   └─ Agent tools read mcp_auth_token via header_provider

10. Response
    └─ If MCP_AUTH_MODE=ibmi: add X-MCP-Auth-Status header
```

### Response Headers

| Header | Values | When |
|--------|--------|------|
| `X-MCP-Auth-Status` | `ok`, `no-connection`, `credential-error`, `auth-failed`, `invalid-connection` | `MCP_AUTH_MODE=ibmi` |
| `X-RateLimit-Limit` | requests per window | Always (when rate limiter active) |
| `X-RateLimit-Remaining` | remaining requests | Always |
| `X-RateLimit-Reset` | window reset timestamp | Always |
| `Retry-After` | seconds | On 429 |

---

## 8. Multi-System Agent Orchestration

The multi-system security team enables parallel scans across all IBM i systems registered to a caller. This requires a different auth pattern than standard per-request agents.

### Problem

Standard agents use a contextvar-based `header_provider` to inject MCP tokens. This works for single-system requests where one token flows through one agent. Multi-system teams need multiple agents running in parallel, each targeting a different IBM i system with its own MCP token. Contextvars don't propagate across asyncio tasks created by the team coordinator.

### Solution: Pre-acquired Token Baking

```
1. Team factory receives request with authenticated API key
2. Read current_api_key_id from contextvar
3. Fetch all active connections for that API key
4. Acquire MCP tokens for all connections concurrently (asyncio.gather)
5. Create per-system agents, each with MCPTools bound to a specific token:
   MCPTools(
       server_params=StreamableHTTPClientParams(
           url=MCP_URL,
           headers={"Authorization": f"Bearer {token}"},
       ),
       refresh_connection=True,
   )
6. Team coordinator delegates tasks across agents
```

Tokens are baked into `StreamableHTTPClientParams.headers` at agent creation time — no contextvar, no `header_provider`, no cross-task issues. Each agent's `MCPTools` carries its own auth headers as immutable configuration.

`refresh_connection=True` ensures each agent run creates a fresh MCP transport connection, keeping anyio cancel scopes within a single task.

### Tenant Isolation in Multi-System Context

The multi-system utilities (`agents/utils/multi_system.py`) fetch connections using `ConnectionsService.list_connections(api_key_id)`, which is scoped by the authenticated caller's API key. A multi-system team can only scan systems the caller has registered — it cannot discover or access other users' connections.

---

## 9. Rate Limiting

In-memory sliding-window rate limiter. Two checks per request:

1. **By client IP** — before any auth processing
2. **By API key ID** — after successful authentication

Configurable via `AUTH_RATE_LIMIT` (format: `requests/window_seconds`, default: `100/60`).

| Property | Value |
|----------|-------|
| Algorithm | Sliding window (timestamp list per key) |
| Storage | In-memory (resets on container restart) |
| Thread safety | `threading.Lock` |
| Scope | Per-process (not shared across replicas) |

This is abuse prevention, not a security boundary. For production rate limiting across replicas, deploy an external rate limiter (e.g., API gateway, Redis-backed limiter).

---

## 10. Database Schema

### `api_keys`

```sql
CREATE TABLE api_keys (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name          VARCHAR(255) NOT NULL,
    key_hash      VARCHAR(64) NOT NULL UNIQUE,
    key_prefix    VARCHAR(16) NOT NULL,
    scopes        JSONB NOT NULL DEFAULT '["agents:run","teams:run","workflows:run"]',
    is_active     BOOLEAN NOT NULL DEFAULT TRUE,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at    TIMESTAMPTZ,
    revoked_at    TIMESTAMPTZ,
    last_used_at  TIMESTAMPTZ
);
CREATE INDEX idx_api_keys_key_hash ON api_keys (key_hash);
```

### `system_connections`

```sql
CREATE TABLE system_connections (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    api_key_id      UUID NOT NULL REFERENCES api_keys(id) ON DELETE CASCADE,
    name            VARCHAR(255) NOT NULL,
    host            VARCHAR(255) NOT NULL,
    port            INTEGER NOT NULL DEFAULT 8076,
    ibmi_user       TEXT NOT NULL,        -- Fernet-encrypted
    ibmi_password   TEXT NOT NULL,        -- Fernet-encrypted
    is_default      BOOLEAN NOT NULL DEFAULT FALSE,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ,
    last_connected  TIMESTAMPTZ,
    UNIQUE(api_key_id, name)
);
CREATE INDEX idx_system_connections_api_key ON system_connections (api_key_id);
```

The `ON DELETE CASCADE` on `api_key_id` ensures that revoking/deleting an API key automatically removes all associated connections.

---

## 11. API Reference

### Authentication Endpoints

| Method | Path | Scope | Description |
|--------|------|-------|-------------|
| `GET` | `/auth/me` | any valid key | Metadata about the authenticated API key |
| `POST` | `/auth/keys` | `admin` | Create a new API key (returns plaintext once) |
| `GET` | `/auth/keys` | `admin` | List all keys (metadata only, includes `connection_count`) |
| `GET` | `/auth/keys/{id}` | `admin` | Get key details |
| `DELETE` | `/auth/keys/{id}` | `admin` | Revoke a key |
| `POST` | `/auth/keys/{id}/rotate` | `admin` | Rotate a key (revoke + create new) |

### Connection Management Endpoints

| Method | Path | Scope | Description |
|--------|------|-------|-------------|
| `POST` | `/auth/connections` | any valid key | Register a new IBM i connection |
| `GET` | `/auth/connections` | any valid key | List your connections (credentials redacted) |
| `GET` | `/auth/connections/{id}` | any valid key | Get a single connection |
| `PUT` | `/auth/connections/{id}` | any valid key | Update connection settings or credentials |
| `DELETE` | `/auth/connections/{id}` | any valid key | Delete a connection |
| `PUT` | `/auth/connections/{id}/default` | any valid key | Set as default connection |
| `POST` | `/auth/connections/{id}/test` | any valid key | Test the connection (attempts MCP auth) |
| `GET` | `/auth/connections/admin/all` | `admin` | List all connections across all API keys |

---

## 12. Configuration Reference

### API Key Auth

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `AUTH_ENABLED` | No | `false` | Enable API key authentication |
| `AUTH_MASTER_KEY` | No | — | Bootstrap admin key on first boot (`ixr_...` format) |
| `AUTH_RATE_LIMIT` | No | `100/60` | Rate limit as `requests/window_seconds` |
| `OS_SECURITY_KEY` | No | — | Legacy single shared token |
| `CORS_ORIGINS` | No | — | Comma-separated allowed origins |

### Multi-User IBM i Auth

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `MCP_AUTH_MODE` | No | `none` | Set to `ibmi` for per-user IBM i connections |
| `AUTH_ENCRYPTION_KEY` | Yes (when ibmi) | — | Fernet key for encrypting credentials at rest |
| `IBMI_HTTP_AUTH_ENABLED` | Yes (when ibmi) | `false` | Tells the MCP server to require per-user auth |
| `IBMI_AUTH_KEY_ID` | No | `ixora` | Key ID sent in MCP auth requests |
| `IBMI_AUTH_ALLOW_HTTP` | No | `false` | Allow non-TLS MCP auth (required for local Docker) |
| `IBMI_AUTH_TOKEN_EXPIRY_SECONDS` | No | `3600` | MCP token lifetime in seconds |
| `IBMI_AUTH_MAX_CONCURRENT_SESSIONS` | No | `100` | Max concurrent MCP sessions |
| `MCP_UPSTREAM_URL` | No | `http://ibmi-mcp-server:3010` | MCP server base URL |

### Shared MCP Credentials (no auth mode)

| Variable | Description |
|----------|-------------|
| `DB2i_HOST` | IBM i hostname |
| `DB2i_USER` | IBM i user profile |
| `DB2i_PASS` | IBM i password |

---

## Module Index

| File | Purpose |
|------|---------|
| `auth/service.py` | API key generation, SHA-256 hashing, CRUD, bootstrap |
| `auth/middleware.py` | Starlette middleware — key validation, rate limiting, MCP connection resolution |
| `auth/router.py` | `/auth/me` and `/auth/keys` management endpoints |
| `auth/connections.py` | `system_connections` table CRUD with Fernet encryption |
| `auth/connections_router.py` | `/auth/connections` REST API |
| `auth/dependencies.py` | `require_scope()` and `require_auth()` FastAPI dependencies |
| `auth/encryption.py` | Fernet encrypt/decrypt wrappers |
| `auth/mcp_tokens.py` | RSA+AES-256-GCM credential exchange, token caching, `mcp_header_provider` |
| `auth/context.py` | Per-request context variables (`mcp_auth_token`, `mcp_connection_id`, `current_api_key_id`) |
| `auth/rate_limit.py` | In-memory sliding-window rate limiter |
| `agents/utils/lazy_mcp.py` | `LazyMCPTools` — deferred MCP connection for contextvar-based auth |
| `agents/utils/multi_system.py` | Multi-system utilities — connection listing, token acquisition, `MCPTools` factory |
| `agents/utils/toolsets.py` | `ixora_tools()` factory — selects `LazyMCPTools` or `MCPTools` based on auth mode |
