# Authentication

Ixora supports two authentication layers that can be used independently or together:

1. **API Key Auth** — Protects the AgentOS API with bearer tokens
2. **Multi-User IBM i Auth** — Each user brings their own IBM i credentials

Both are **off by default**. For local agent development, no auth configuration is needed — just leave `AUTH_ENABLED` unset (or `false`) and agents connect to the MCP server using the shared credentials in `.env`.

## Turning Auth On and Off

| Variable | Default | Effect |
|----------|---------|--------|
| `AUTH_ENABLED` | `false` | When `false`, all API requests pass through without authentication |
| `MCP_AUTH_MODE` | `none` | When `none`, agents use shared MCP credentials from `.env` (single-user) |

To enable everything: set `AUTH_ENABLED=true` and `MCP_AUTH_MODE=ibmi`.
To disable everything: unset both (or set to `false` / `none`).

`AUTH_ENABLED=true` is a prerequisite for `MCP_AUTH_MODE=ibmi` — multi-user auth requires API key auth to identify callers.

## Quick Start

The fastest path to a fully configured multi-user setup:

```bash
# 1. Generate all keys and update .env
uv run setup-auth

# 2. Start services with auth enabled (add --profile auth for system-ui)
docker compose -f compose.yaml -f compose.auth.yaml up -d

# 3. Register your first IBM i connection
uv run connections create \
    --name "my-system" \
    --host my-ibmi.example.com \
    --user MYUSER \
    --default

# 4. Test it
uv run connections test <connection-id>
```

## Documentation

| Document | Description |
|----------|-------------|
| [Auth Spec](docs/AUTH_SPEC.md) | Complete technical specification — cryptography, request lifecycle, tenant isolation |
| [API Keys](docs/api-keys.md) | Key format, lifecycle, scopes, CLI, and REST API |
| [Multi-User Auth](docs/multi-user-auth.md) | IBM i connection management, credential flow, architecture |
| [Environment Variables](docs/env-reference.md) | Complete reference for all auth-related env vars |
| [Security](docs/security.md) | Credential storage, tenant isolation, encryption details |

## Module Structure

| File | Purpose |
|------|---------|
| `service.py` | API key generation, SHA-256 hashing, CRUD, bootstrap |
| `middleware.py` | Starlette middleware — token validation, rate limiting, MCP connection resolution |
| `router.py` | `/auth/keys` management endpoints |
| `connections.py` | `system_connections` table CRUD |
| `connections_router.py` | `/auth/connections` REST API |
| `connections_cli.py` | `uv run connections` admin CLI |
| `cli.py` | `uv run apikeys` admin CLI |
| `dependencies.py` | `require_scope()` and `require_auth()` FastAPI dependencies |
| `encryption.py` | Fernet encryption for credentials at rest |
| `mcp_tokens.py` | RSA+AES-256-GCM credential exchange and token caching |
| `context.py` | Per-request context variables (`mcp_auth_token`, `mcp_connection_id`, `current_api_key_id`) |
| `rate_limit.py` | In-memory sliding-window rate limiter |
