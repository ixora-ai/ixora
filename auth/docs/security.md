# Security

## Credential Storage

IBM i credentials are encrypted at rest using Fernet (AES-128-CBC + HMAC-SHA256). The encryption key (`AUTH_ENCRYPTION_KEY`) is loaded from an environment variable.

**Important:** If `AUTH_ENCRYPTION_KEY` is lost or changed, all stored credentials become permanently undecryptable. Users would need to re-register their connections. Treat this key as critical infrastructure.

## Tenant Isolation

Every database query for connections includes `WHERE api_key_id = :api_key_id`, derived server-side from the authenticated request. The `X-System-Connection` header is resolved through the same scoped queries. One user cannot access another user's connections through any path.

## API Key Security

- Keys use the format `ixr_<base64url-encoded 256-bit random>`
- Only the SHA-256 hash is stored — the plaintext is returned once at creation time
- Constant-time comparison for legacy key verification
- Keys can be revoked, rotated, and scoped

## In-Transit Encryption

Credentials are encrypted using RSA+AES-256-GCM before being sent to the MCP server. Inside the Docker network, communication uses HTTP (set `IBMI_AUTH_ALLOW_HTTP=true`). For production deployments outside Docker, configure TLS between the AgentOS API and MCP server.

## Multi-System Teams

When the multi-system security team scans across IBM i systems, it creates per-system agents at team creation time. Each agent receives a pre-acquired MCP Bearer token baked into its `MCPTools` headers — tokens are not passed via contextvars to avoid cross-task cancel scope issues. The team factory fetches all connections for the authenticated API key using `current_api_key_id` from the request context, maintaining tenant isolation.

## System UI (Admin Dashboard)

The system-ui is a React SPA served via nginx (`auth` Docker Compose profile, port 3001). It stores the API key in browser `localStorage` for session persistence. Since React escapes output by default, XSS risk is minimal. The dashboard communicates with the AgentOS API over the same network — configure `CORS_ORIGINS` to restrict allowed origins.

All admin operations (key management, cross-user connection listing) are enforced server-side via `require_scope("admin")`. The system-ui is a convenience layer — it cannot bypass server-side authorization.

## Rate Limiting

In-memory sliding-window rate limiter keyed by API key hash (or IP for unauthenticated requests). Configurable via `AUTH_RATE_LIMIT` (default: `100/60` = 100 requests per 60 seconds). Resets on container restart — this is abuse prevention, not a security guarantee.
