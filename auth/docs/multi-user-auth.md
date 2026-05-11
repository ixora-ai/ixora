# Multi-User IBM i Authentication

When `MCP_AUTH_MODE=ibmi`, each API key holder can register their own IBM i system connections. The system automatically:

1. Resolves the caller's IBM i connection on each request
2. Acquires an MCP Bearer token using RSA-encrypted credential exchange
3. Injects the token into all MCP tool calls via Agno's `header_provider`

Different users can connect to different IBM i systems (or the same system with different profiles) through a single Ixora deployment.

## Prerequisites

Multi-user auth requires API key auth (`AUTH_ENABLED=true`) to identify callers.

## Setup

```bash
# One-command setup: generates RSA keys, Fernet key, master API key, updates .env
uv run setup-auth

# Start services with auth enabled
docker compose -f compose.yaml -f compose.auth.yaml up -d --build
```

### What `setup-auth` does

1. Generates a 2048-bit RSA keypair in `secrets/` (for MCP server credential exchange)
2. Generates a Fernet encryption key (for credentials stored in PostgreSQL)
3. Generates a master API key (or keeps existing one)
4. Updates `.env` with all required values

### Manual setup

If you prefer to configure manually:

**Step 1: Generate RSA keypair**

```bash
mkdir -p secrets
openssl genpkey -algorithm RSA -out secrets/private.pem -pkeyopt rsa_keygen_bits:2048
openssl rsa -pubout -in secrets/private.pem -out secrets/public.pem
chmod 600 secrets/private.pem
```

**Step 2: Generate encryption key**

```bash
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

**Step 3: Configure `.env`**

```bash
AUTH_ENABLED=true
AUTH_MASTER_KEY=ixr_your-master-key
MCP_AUTH_MODE=ibmi
AUTH_ENCRYPTION_KEY=<fernet-key-from-step-2>
IBMI_HTTP_AUTH_ENABLED=true
IBMI_AUTH_KEY_ID=ixora
IBMI_AUTH_ALLOW_HTTP=true    # Required for local Docker (non-TLS)
```

**Step 4: Start with auth and register a connection**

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
| `POST` | `/auth/connections/{id}/test` | any valid key | Test the connection (attempts MCP auth) |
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
| `ok` | Connection resolved and MCP token acquired |
| `no-connection` | No default connection configured (register one first) |
| `credential-error` | Could not decrypt stored credentials (encryption key mismatch?) |
| `auth-failed` | MCP server rejected the credentials |
| `invalid-connection` | The `X-System-Connection` header value was not found |

## Architecture

```
Request --> API Key Auth --> Resolve Connection --> Decrypt Credentials
    --> RSA+AES Encrypt --> MCP Server Auth --> Cache Token
    --> Set contextvar --> MCPTools header_provider --> IBM i
```

### Key components

| Module | Purpose |
|--------|---------|
| `auth/context.py` | Per-request context variables (`mcp_auth_token`, `mcp_connection_id`, `current_api_key_id`) |
| `auth/encryption.py` | Fernet encryption for credentials stored in PostgreSQL |
| `auth/connections.py` | CRUD for the `system_connections` table |
| `auth/connections_router.py` | REST API for connection management |
| `auth/mcp_tokens.py` | RSA+AES-256-GCM credential exchange and token caching |
| `auth/middleware.py` | Per-request connection resolution and token injection |
| `agents/utils/toolsets.py` | `ixora_tools()` helper that injects `header_provider` |
| `agents/utils/lazy_mcp.py` | `LazyMCPTools` — defers MCP connection until auth token is available |

### Credential exchange detail

Uses hybrid RSA+AES-256-GCM encryption:

1. Fetches the MCP server's RSA public key (cached 5 minutes)
2. Generates a random 256-bit AES key
3. Encrypts credentials JSON with AES-256-GCM
4. Wraps the AES key with RSA-OAEP (SHA-256)
5. POSTs the encrypted payload to the MCP server's auth endpoint

### Token caching

Tokens are cached in memory by connection ID with proactive refresh at 80% of lifetime (default: 48 minutes for a 1-hour token). The cache is bounded to 500 entries with automatic eviction of expired entries.

## Zero-Impact Default

When `MCP_AUTH_MODE` is not set (or set to `none`):

- No connection services are initialized in the middleware
- No `header_provider` is injected into MCPTools
- The `/auth/connections` endpoints exist but require authentication (protected by `require_auth`)
- All agents work exactly as before using the MCP server's default credentials from `.env`
