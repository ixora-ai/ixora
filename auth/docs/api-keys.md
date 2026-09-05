# API Key Authentication

When `AUTH_ENABLED=true`, every request to the AgentOS API must include a valid bearer token:

```
Authorization: Bearer ixr_<token>
```

## Setup

```bash
# Add to .env
AUTH_ENABLED=true
AUTH_MASTER_KEY=ixr_<your-key-here>

# Or generate everything automatically
uv run setup-auth
```

The master key is registered automatically on first boot with `admin` scopes.

## Key Format

Keys use the prefix `ixr_` followed by 32 bytes of `secrets.token_urlsafe` (~43 characters):

```
ixr_A7bC9dEfGhIjKlMnOpQrStUvWxYz0123456789-_ab
```

Only the SHA-256 hash is stored. The prefix (`ixr_A7bC9dEf`) is stored separately for identification in logs and listings.

## Scopes

| Scope | Grants |
|-------|--------|
| `admin` | Full access including key management; also AgentOS's admin scope — `/queue/*` operator routes, `caller_is_admin` (session-ownership bypass on run routes), draft previews |
| `agents:run` | Run agents |
| `teams:run` | Run teams |
| `workflows:run` | Run workflows |

The `admin` scope bypasses all scope checks. Keys created without explicit scopes get `["agents:run", "teams:run", "workflows:run"]`.

AgentOS has its own admin scope, `agent_os:admin` by default, which no `ixr_` key carries. The auth middleware stamps `request.state.admin_scope = "admin"` on every authenticated request, telling AgentOS to read ixora's `admin` scope as its admin scope instead — so admin keys (and the legacy `OS_SECURITY_KEY`) satisfy AgentOS's admin gates with no key reissue. The stamp *names* the admin scope; it does not grant it, so keys without `admin` in their scope list are unaffected. With `AUTH_ENABLED=false` nothing is stamped and AgentOS treats the deployment as unenforced.

## CLI (`uv run apikeys`)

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

## REST API

| Method | Path | Scope | Description |
|--------|------|-------|-------------|
| `GET` | `/auth/me` | any valid key | Metadata about the authenticated API key |
| `POST` | `/auth/keys` | `admin` | Create key (returns plaintext once) |
| `GET` | `/auth/keys` | `admin` | List keys (metadata only, includes `connection_count`) |
| `GET` | `/auth/keys/{id}` | `admin` | Get key details |
| `DELETE` | `/auth/keys/{id}` | `admin` | Revoke key |
| `POST` | `/auth/keys/{id}/rotate` | `admin` | Rotate key |

### Example: Create a key

```bash
curl -X POST -H "Authorization: Bearer $MASTER_KEY" \
  -H "Content-Type: application/json" \
  -d '{"name": "my-app", "scopes": ["agents:run", "teams:run"]}' \
  http://localhost:8000/auth/keys
```

## Legacy Mode

For backwards compatibility, `OS_SECURITY_KEY` is still supported as a single shared token. API key auth takes precedence when both are configured.

## Exempt Paths

These never require authentication: `/health`, `/healthz`, `/status`, `/docs`, `/redoc`, `/openapi.json`

## How It Works

```
Request --> APIKeyAuthMiddleware --> AgentOS routes
              |
              +-- Exempt path (/health, /docs)? --> pass through
              +-- AUTH_ENABLED=false? --> pass through
              +-- No Bearer token? --> 401
              +-- Matches AgentOS's internal service token? --> __scheduler__, continue
              +-- Hash token, lookup in api_keys table --> set request.state, continue
              +-- Try OS_SECURITY_KEY fallback --> continue
              +-- Nothing matched --> 401
```

The internal service token is the credential agno's scheduler executor uses when it fires a schedule against this server's own run endpoint. The schedule's owner key is still held to the `api_keys` checks above (active, not revoked, not expired) — a fired schedule whose owner would no longer verify is refused with 401; see [Scheduled runs](../README.md#scheduled-runs) in the auth README.

## carbon-ui Integration

The frontend sends `Authorization: Bearer <token>` on every request. To use with auth enabled:

- **Local dev**: Paste your API key into the AgentOS endpoint selector's "Auth token" field
- **Or**: Set `NEXT_PUBLIC_OS_SECURITY_KEY=ixr_<key>` in carbon-ui's environment
