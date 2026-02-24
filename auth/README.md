# Auth Module

API key authentication for Ixora AgentOS. Keys are SHA-256 hashed in PostgreSQL — plaintext is never stored.

## Quick Start

```bash
# 1. Enable auth (add to .env)
AUTH_ENABLED=true
AUTH_MASTER_KEY=ixr_<your-key-here>

# 2. Generate a master key
python -c "from auth.service import AuthService; print(AuthService.generate_key())"

# 3. Start the app — master key is auto-registered on first boot
uv run python -m app.main
```

## Environment Variables

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `AUTH_ENABLED` | No | `false` | Set to `true` to enable auth |
| `AUTH_MASTER_KEY` | No | - | Bootstrap key with `admin` scope (registered on first boot) |
| `AUTH_RATE_LIMIT` | No | `100/60` | Rate limit as `requests/seconds` |
| `OS_SECURITY_KEY` | No | - | Legacy single-token fallback (still works) |

## CLI

```bash
# List all keys
uv run apikeys list

# Create a key
uv run apikeys create --name "ci-pipeline" --scopes agents:run
uv run apikeys create --name "adam-dev"

# Inspect a key
uv run apikeys get <uuid>

# Revoke a key
uv run apikeys revoke <uuid>

# Rotate (revoke old, create new with same config)
uv run apikeys rotate <uuid>

# JSON output for scripting
uv run apikeys --json list
```

The CLI reads `AUTH_MASTER_KEY` and `IXORA_URL` (default `http://localhost:8000`) from env vars or `.env`.

## API Endpoints

All require `admin` scope.

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/auth/keys` | Create key (returns plaintext once) |
| `GET` | `/auth/keys` | List keys (metadata only) |
| `GET` | `/auth/keys/{id}` | Get key details |
| `DELETE` | `/auth/keys/{id}` | Revoke key |
| `POST` | `/auth/keys/{id}/rotate` | Rotate key |

### Create a key

```bash
curl -X POST -H "Authorization: Bearer $MASTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{"name": "my-app", "scopes": ["agents:run", "teams:run"]}' \
  http://localhost:8000/auth/keys
```

## How It Works

```
Request → APIKeyAuthMiddleware → AgentOS routes
            │
            ├─ Exempt path (/health, /docs)? → pass through
            ├─ AUTH_ENABLED=false? → pass through
            ├─ No Bearer token? → 401
            ├─ Hash token, lookup in api_keys table → set request.state, continue
            ├─ Try OS_SECURITY_KEY fallback → continue
            └─ Nothing matched → 401
```

### Key format

Keys use the prefix `ixr_` followed by 32 bytes of `secrets.token_urlsafe` (~43 characters):

```
ixr_A7bC9dEfGhIjKlMnOpQrStUvWxYz0123456789-_ab
```

Only the SHA-256 hash is stored. The prefix (`ixr_A7bC9dEf`) is stored separately for identification in logs and listings.

### Scopes

| Scope | Grants |
|-------|--------|
| `admin` | Full access including key management |
| `agents:run` | Run agents |
| `teams:run` | Run teams |
| `workflows:run` | Run workflows |

The `admin` scope bypasses all scope checks. Keys created without explicit scopes get `["agents:run", "teams:run", "workflows:run"]`.

### Exempt paths

These never require authentication: `/health`, `/healthz`, `/status`, `/docs`, `/redoc`, `/openapi.json`

## agent-ui Integration

The frontend already sends `Authorization: Bearer <token>` on every request. To use with auth enabled:

- **Local dev**: Paste your API key into the AgentOS endpoint selector's "Auth token" field
- **Or**: Set `NEXT_PUBLIC_OS_SECURITY_KEY=ixr_<key>` in agent-ui's environment

## Module Structure

| File | Purpose |
|------|---------|
| `service.py` | Key generation, SHA-256 hashing, CRUD, bootstrap |
| `middleware.py` | Starlette middleware — token validation, rate limiting, exempt paths |
| `router.py` | `/auth/keys` management endpoints |
| `dependencies.py` | `require_scope()` and `require_auth()` FastAPI dependencies |
| `rate_limit.py` | In-memory sliding-window rate limiter |
| `cli.py` | `apikeys` admin CLI |
