# Authentication

Ixora supports two authentication modes that can be used independently or together:

1. **API Key Authentication** — Protects the AgentOS API with bearer tokens
2. **Multi-User IBM i Auth** — Each user brings their own IBM i credentials

## API Key Authentication

When `AUTH_ENABLED=true`, every request must include a valid bearer token:

```
Authorization: Bearer ixr_<token>
```

### Setup

```bash
# In .env
AUTH_ENABLED=true
AUTH_MASTER_KEY=ixr_your-master-key-here   # Bootstrap admin key
```

The master key is registered automatically on first boot with admin scopes.

### Key Management API

All key management requires the `admin` scope.

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/auth/keys` | POST | Create a new API key |
| `/auth/keys` | GET | List all keys (metadata only) |
| `/auth/keys/{id}` | GET | Get key details |
| `/auth/keys/{id}/revoke` | POST | Revoke a key |
| `/auth/keys/{id}/rotate` | POST | Rotate a key (revoke old, create new) |

### Scopes

Keys are created with default scopes: `agents:run`, `teams:run`, `workflows:run`. Admin keys also have the `admin` scope.

### Legacy Mode

For backwards compatibility, `OS_SECURITY_KEY` is still supported as a single shared token. API key auth takes precedence when both are configured.

---

## Multi-User IBM i Authentication

When `MCP_AUTH_MODE=ibmi`, each API key holder can register their own IBM i system connections. The system automatically:

1. Resolves the caller's IBM i connection on each request
2. Acquires an MCP Bearer token using RSA-encrypted credential exchange
3. Injects the token into all MCP tool calls via Agno's `header_provider`

This means different users can connect to different IBM i systems (or the same system with different profiles) through a single Ixora deployment.

### Architecture

```
Request → API Key Auth → Resolve Connection → Decrypt Credentials
    → RSA+AES Encrypt → MCP Server Auth → Cache Token
    → Set contextvar → MCPTools header_provider → IBM i
```

**Key components:**

| Module | Purpose |
|--------|---------|
| `auth/context.py` | Per-request context variables (`mcp_auth_token`, `mcp_connection_id`) |
| `auth/encryption.py` | Fernet encryption for credentials stored in PostgreSQL |
| `auth/connections.py` | CRUD for the `system_connections` table |
| `auth/connections_router.py` | REST API for connection management |
| `auth/mcp_tokens.py` | RSA+AES-256-GCM credential exchange and token caching |
| `auth/middleware.py` | Per-request connection resolution and token injection |
| `agents/utils/toolsets.py` | `mcp_tools()` helper that injects `header_provider` |

### Quick Start

The fastest way to set up multi-user auth:

```bash
uv run python scripts/setup_multi_auth.py
```

This single command:
- Generates RSA keypair in `secrets/`
- Generates a Fernet encryption key
- Generates a master API key
- Updates your `.env` with all required values

Then restart and register your first connection:

```bash
docker compose up -d --build

uv run python scripts/register_connection.py \
    --host my-ibmi.example.com \
    --user MYUSER \
    --default
```

### Manual Setup

If you prefer to configure manually:

**Step 1: Generate RSA keypair** (for MCP server credential exchange)

```bash
./scripts/generate_mcp_keys.sh
```

**Step 2: Generate encryption key** (for credentials stored in PostgreSQL)

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

**Step 3: Configure `.env`**

```bash
# Required — enables API key auth (prerequisite for multi-user)
AUTH_ENABLED=true
AUTH_MASTER_KEY=ixr_your-master-key

# Required — enables multi-user IBM i auth
MCP_AUTH_MODE=ibmi
AUTH_ENCRYPTION_KEY=<fernet-key-from-step-2>

# Required — tells the MCP server to require per-user auth
IBMI_HTTP_AUTH_ENABLED=true
IBMI_AUTH_KEY_ID=ixora

# Required for local Docker development (non-TLS)
IBMI_AUTH_ALLOW_HTTP=true
```

**Step 4: Restart services**

```bash
docker compose up -d --build
```

**Step 5: Register a connection**

```bash
uv run python scripts/register_connection.py \
    --host my-ibmi.example.com \
    --user MYUSER \
    --token ixr_your-master-key \
    --default
```

Or via the API directly:

```bash
curl -X POST http://localhost:8000/auth/connections \
  -H "Authorization: Bearer ixr_your-master-key" \
  -H "Content-Type: application/json" \
  -d '{"name": "Production", "host": "my-ibmi.example.com",
       "user": "MYUSER", "password": "MYPASS", "is_default": true}'
```

### Connection Management API

All endpoints require authentication and are scoped to the caller's API key. One user cannot see or modify another user's connections.

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/auth/connections` | POST | Register a new IBM i connection |
| `/auth/connections` | GET | List all connections (credentials redacted) |
| `/auth/connections/{id}` | GET | Get a single connection |
| `/auth/connections/{id}` | PUT | Update connection settings or credentials |
| `/auth/connections/{id}` | DELETE | Delete a connection |
| `/auth/connections/{id}/default` | PUT | Set as default connection |
| `/auth/connections/{id}/test` | POST | Test the connection (attempts MCP auth) |

### Selecting a Connection

By default, the middleware uses the caller's **default connection**. To use a different connection for a specific request, set the `X-System-Connection` header:

```bash
# By connection ID
curl -H "X-System-Connection: <uuid>" ...

# By connection name
curl -H "X-System-Connection: Production" ...
```

### Response Headers

When `MCP_AUTH_MODE=ibmi`, responses include an `X-MCP-Auth-Status` header:

| Value | Meaning |
|-------|---------|
| `ok` | Connection resolved and MCP token acquired |
| `no-connection` | No default connection configured (register one first) |
| `credential-error` | Could not decrypt stored credentials (encryption key mismatch?) |
| `auth-failed` | MCP server rejected the credentials |

### How It Works Internally

1. **Middleware** (`auth/middleware.py`): After API key validation, looks up the user's default connection (or the one specified via `X-System-Connection`). Decrypts stored credentials and acquires an MCP Bearer token.

2. **Token caching** (`auth/mcp_tokens.py`): Tokens are cached in memory by connection ID with proactive refresh at 80% of lifetime (default: 48 minutes for a 1-hour token). The cache is bounded to 500 entries with automatic eviction of expired entries.

3. **Credential exchange**: Uses hybrid RSA+AES-256-GCM encryption:
   - Fetches the MCP server's RSA public key (cached 5 minutes)
   - Generates a random 256-bit AES key
   - Encrypts credentials JSON with AES-256-GCM
   - Wraps the AES key with RSA-OAEP (SHA-256)
   - POSTs the encrypted payload to the MCP server's auth endpoint

4. **Header injection** (`agents/utils/toolsets.py`): The `mcp_tools()` helper conditionally adds a `header_provider` callback that reads the per-request token from a context variable and injects it as a `Bearer` token on all MCP requests.

### Zero-Impact Default

When `MCP_AUTH_MODE` is not set (or set to `none`):

- No connection services are initialized
- No `header_provider` is injected into MCPTools
- The `/auth/connections` endpoints are not mounted
- All agents work exactly as before using the MCP server's default credentials from `.env`

---

## Security Considerations

### Credential Storage

IBM i credentials are encrypted at rest using Fernet (AES-128-CBC + HMAC-SHA256). The encryption key (`AUTH_ENCRYPTION_KEY`) is loaded from an environment variable.

**Important:** If `AUTH_ENCRYPTION_KEY` is lost or changed, all stored credentials become permanently undecryptable. Users would need to re-register their connections. There is no key rotation mechanism — treat this key as critical infrastructure.

### Tenant Isolation

Every database query for connections includes `WHERE api_key_id = :api_key_id`, derived server-side from the authenticated request. The `X-System-Connection` header is resolved through the same scoped queries. One user cannot access another user's connections through any path.

### API Key Security

- Keys use the format `ixr_<base64url-encoded 256-bit random>`
- Only the SHA-256 hash is stored — the plaintext is returned once at creation time
- Constant-time comparison for legacy key verification
- Keys can be revoked, rotated, and scoped

### In-Transit Encryption

Credentials are encrypted using RSA+AES-256-GCM before being sent to the MCP server. Inside the Docker network, communication uses HTTP. For production deployments outside Docker, configure TLS between the AgentOS API and MCP server.

---

## Environment Variables Reference

### API Key Auth

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `AUTH_ENABLED` | No | `false` | Enable API key authentication |
| `AUTH_MASTER_KEY` | No | — | Bootstrap admin key on first boot |
| `AUTH_RATE_LIMIT` | No | `100/60` | Rate limit (requests/window_seconds) |
| `OS_SECURITY_KEY` | No | — | Legacy single shared token |

### Multi-User IBM i Auth

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `MCP_AUTH_MODE` | No | `none` | Set to `ibmi` to enable multi-user auth |
| `AUTH_ENCRYPTION_KEY` | When ibmi | — | Fernet key for credential encryption |
| `IBMI_HTTP_AUTH_ENABLED` | When ibmi | `false` | Enable MCP server auth mode |
| `IBMI_AUTH_KEY_ID` | When ibmi | `ixora` | Key ID for MCP auth (must match server) |
| `IBMI_AUTH_ALLOW_HTTP` | Dev only | `false` | Allow non-TLS MCP auth (Docker dev) |
| `IBMI_AUTH_TOKEN_EXPIRY_SECONDS` | No | `3600` | MCP token lifetime |
| `IBMI_AUTH_MAX_CONCURRENT_SESSIONS` | No | `100` | Max concurrent MCP sessions |
| `MCP_UPSTREAM_URL` | No | `http://ibmi-mcp-server:3010` | MCP server base URL |

---

## Scripts

| Script | Description |
|--------|-------------|
| `scripts/setup_multi_auth.py` | One-command setup: generates all keys, updates `.env` |
| `scripts/register_connection.py` | Register and test an IBM i connection from the CLI |
| `scripts/generate_mcp_keys.sh` | Generate RSA keypair only (called by setup script) |
