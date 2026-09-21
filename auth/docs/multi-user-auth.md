# Multi-User IBM i Authentication

When `MCP_AUTH_MODE=ibmi`, each API key holder can register their own IBM i system connections. The system automatically:

1. Resolves the caller's IBM i connection on each request
2. Decrypts its stored credentials into per-request context variables
3. Opens (and pools) that user's own IBM i job in-process over Mapepire for every tool call

Different users can connect to different IBM i systems (or the same system with different profiles) through a single Ixora deployment.

## Prerequisites

Multi-user auth requires API key auth (`AUTH_ENABLED=true`) to identify callers.

## Setup

```bash
# One-command setup: generates the Fernet key and master API key, updates .env
uv run setup-auth

# Start services with auth enabled
docker compose -f compose.yaml -f compose.auth.yaml up -d --build
```

### What `setup-auth` does

1. Generates a Fernet encryption key (for credentials stored in PostgreSQL)
2. Generates a master API key (or keeps existing one)
3. Updates `.env` with both values

### Manual setup

If you prefer to configure manually:

**Step 1: Generate encryption key**

```bash
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

**Step 2: Configure `.env`**

```bash
AUTH_ENABLED=true
AUTH_MASTER_KEY=ixr_your-master-key
MCP_AUTH_MODE=ibmi
AUTH_ENCRYPTION_KEY=<fernet-key-from-step-1>
```

**Step 3: Start with auth and register a connection**

```bash
docker compose -f compose.yaml -f compose.auth.yaml up -d --build

uv run connections create \
    --name "my-system" \
    --host my-ibmi.example.com \
    --user MYUSER \
    --default
```

## Connection Management

### CLI (`uv run connections`)

```bash
# List all connections for your API key
uv run connections list

# Register a new connection (prompts for password)
uv run connections create --name "Production" --host ibmi.example.com --user MYUSER --default

# Test a connection
uv run connections test <connection-id>

# Set a different default
uv run connections set-default <connection-id>

# Update credentials
uv run connections update <connection-id> --user NEWUSER

# Delete a connection
uv run connections delete <connection-id>

# JSON output for scripting
uv run connections --json list
```

### REST API

All endpoints require authentication and are scoped to the caller's API key. One user cannot see or modify another user's connections.

| Method | Path | Scope | Description |
|--------|------|-------|-------------|
| `POST` | `/auth/connections` | any valid key | Register a new IBM i connection |
| `GET` | `/auth/connections` | any valid key | List your connections (credentials redacted) |
| `GET` | `/auth/connections/{id}` | any valid key | Get a single connection |
| `PUT` | `/auth/connections/{id}` | any valid key | Update connection settings or credentials |
| `DELETE` | `/auth/connections/{id}` | any valid key | Delete a connection |
| `PUT` | `/auth/connections/{id}/default` | any valid key | Set as default connection |
| `POST` | `/auth/connections/{id}/test` | any valid key | Test the connection (opens the row's IBM i job and runs `SELECT 1 FROM SYSIBM.SYSDUMMY1`) |
| `GET` | `/auth/connections/admin/all` | `admin` | List all connections across all API keys |

### Shell Script

For environments without the Python CLI:

```bash
./scripts/register_connection.sh \
    --host my-ibmi.example.com \
    --user MYUSER \
    --token ixr_your-master-key \
    --default
```

## Selecting a Connection Per Request

By default, the middleware uses the caller's **default connection**. To use a different connection for a specific request, set the `X-System-Connection` header:

```bash
# By connection ID
curl -H "X-System-Connection: <uuid>" ...

# By connection name
curl -H "X-System-Connection: Production" ...
```

## Response Headers

When `MCP_AUTH_MODE=ibmi`, responses include an `X-MCP-Auth-Status` header:

| Value | Meaning |
|-------|---------|
| `ok` | Connection resolved and its credentials handed to the Mapepire backend for this request |
| `no-connection` | No default connection configured (register one first) |
| `credential-error` | Could not decrypt stored credentials (encryption key mismatch?) |
| `invalid-connection` | The `X-System-Connection` header value was not found |

A wrong IBM i password is not an auth-status value: it surfaces per tool call as `RUNTIME_MAPEPIRE_AUTH_FAILED` in the tool envelope, or as a failed `POST /auth/connections/{id}/test`.

## Architecture

```
Request --> API Key Auth --> Resolve Connection --> Decrypt Credentials
    --> Set contextvars (mcp_ibmi_credentials, mcp_connection_id)
    --> IBMiToolkit --> MapepireBackend (pool keyed by connection id) --> IBM i
```

### Key components

| Module | Purpose |
|--------|---------|
| `auth/context.py` | Per-request context variables (`mcp_ibmi_credentials`, `mcp_connection_id`, `mcp_memory_namespace`, `current_api_key_id`) |
| `auth/encryption.py` | Fernet encryption for credentials stored in PostgreSQL |
| `auth/connections.py` | CRUD for the `system_connections` table |
| `auth/connections_router.py` | REST API for connection management, including `/test` |
| `auth/middleware.py` | Per-request connection resolution; sets the context variables |
| `agents/tools/ibmi/backends/mapepire.py` | `resolve_server()` reads the context variables (or `DB2i_*` in `none` mode) and opens the job |
| `mapepire/pool.py` | One pool per credential; idle jobs swept, LRU-bounded registry, drained on shutdown |

### Pooling detail

Each connection gets its own lazy pool of at most `MAPEPIRE_POOL_MAX_SIZE` jobs (default 4). A background sweeper closes jobs idle longer than `MAPEPIRE_POOL_IDLE_TIMEOUT_SECONDS` (default 300); the process keeps at most `MAPEPIRE_MAX_POOLS` pools (default 32) and evicts the least-recently-used idle one on overflow. Pools live in process memory, so the API runs a single uvicorn worker. Credentials never leave the API process; nothing is cached beyond the open jobs themselves.

## Zero-Impact Default

When `MCP_AUTH_MODE` is not set (or set to `none`):

- No connection services are initialized in the middleware
- The context variables are never set; `resolve_server()` falls through to `DB2i_HOST` / `DB2i_USER` / `DB2i_PASS`
- The `/auth/connections` endpoints exist but require authentication (protected by `require_auth`)
- All agents work exactly as before using the shared credentials from `.env`
