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
| `MCP_AUTH_MODE` | No | `none` | Set to `ibmi` to enable per-user IBM i connections. `none` uses the shared `DB2i_*` credentials. The name is historical; the API opens IBM i jobs itself over Mapepire. |
| `AUTH_ENCRYPTION_KEY` | Yes (when ibmi) | — | Fernet key for encrypting credentials at rest |

Pool sizing for the per-connection IBM i jobs (`MAPEPIRE_POOL_MAX_SIZE`, `MAPEPIRE_POOL_IDLE_TIMEOUT_SECONDS`, `MAPEPIRE_MAX_POOLS`) and the read-only floor (`DB2i_JDBC_OPTIONS`) are documented in [`docs/config.md`](../../docs/config.md#ibm-i-mapepire).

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

API is protected but all users share the same `DB2i_*` credentials.

### Multi-user (full setup)

```bash
AUTH_ENABLED=true
AUTH_MASTER_KEY=ixr_your-key-here
MCP_AUTH_MODE=ibmi
AUTH_ENCRYPTION_KEY=<fernet-key>
```

Each user registers their own IBM i connection. Run `uv run setup-auth` to generate `AUTH_MASTER_KEY` and `AUTH_ENCRYPTION_KEY`.
