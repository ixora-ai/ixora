# Auth Environment Variables Reference

## API Key Auth

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `AUTH_ENABLED` | No | `false` | Enable API key authentication. When `false`, all requests pass through. |
| `AUTH_MASTER_KEY` | No | — | Bootstrap admin key on first boot (format: `ixr_<token>`) |
| `AUTH_RATE_LIMIT` | No | `100/60` | Rate limit as `requests/window_seconds` |
| `OS_SECURITY_KEY` | No | — | Legacy single shared token (still supported, API keys take precedence) |
| `CORS_ORIGINS` | No | — | Comma-separated allowed origins (e.g. `http://localhost:3001,https://os.agno.com`) |

## Multi-User IBM i Auth

These only take effect when `MCP_AUTH_MODE=ibmi`. Setting `MCP_AUTH_MODE=ibmi` requires `AUTH_ENABLED=true`.

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `MCP_AUTH_MODE` | No | `none` | Set to `ibmi` to enable per-user IBM i connections |
| `AUTH_ENCRYPTION_KEY` | Yes (when ibmi) | — | Fernet key for encrypting credentials at rest |
| `IBMI_HTTP_AUTH_ENABLED` | Yes (when ibmi) | `false` | Tells the MCP server to require per-user auth |
| `IBMI_AUTH_KEY_ID` | No | `ixora` | Key ID sent in MCP auth requests (must match server config) |
| `IBMI_AUTH_ALLOW_HTTP` | No | `false` | Allow non-TLS MCP auth (required for local Docker dev) |
| `IBMI_AUTH_TOKEN_EXPIRY_SECONDS` | No | `3600` | MCP token lifetime in seconds |
| `IBMI_AUTH_MAX_CONCURRENT_SESSIONS` | No | `100` | Max concurrent MCP sessions |
| `MCP_UPSTREAM_URL` | No | `http://ibmi-mcp-server:3010` | MCP server base URL |

## CLI Variables

| Variable | Default | Used by |
|----------|---------|---------|
| `IXORA_URL` | `http://localhost:8000` | `uv run apikeys`, `uv run connections` |
| `AUTH_MASTER_KEY` | — | `uv run apikeys`, `uv run connections` (as bearer token) |
| `IXORA_API_URL` | `http://localhost:8000` | `scripts/register_connection.sh` |
| `IXORA_API_TOKEN` | — | `scripts/register_connection.sh` |

## Common Configurations

### Local development (no auth)

```bash
# Nothing to set — auth is off by default
AUTH_ENABLED=false   # or just omit
MCP_AUTH_MODE=none   # or just omit
```

Agents use shared credentials from `DB2i_HOST`, `DB2i_USER`, `DB2i_PASS`.

### Single-user with API key protection

```bash
AUTH_ENABLED=true
AUTH_MASTER_KEY=ixr_your-key-here
```

API is protected but all users share the same MCP credentials.

### Multi-user (full setup)

```bash
AUTH_ENABLED=true
AUTH_MASTER_KEY=ixr_your-key-here
MCP_AUTH_MODE=ibmi
AUTH_ENCRYPTION_KEY=<fernet-key>
IBMI_HTTP_AUTH_ENABLED=true
IBMI_AUTH_KEY_ID=ixora
IBMI_AUTH_ALLOW_HTTP=true
```

Each user registers their own IBM i connection. Run `uv run setup-auth` to generate all values.
