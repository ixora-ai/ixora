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

## Rate Limiting

In-memory sliding-window rate limiter keyed by API key hash (or IP for unauthenticated requests). Configurable via `AUTH_RATE_LIMIT` (default: `100/60` = 100 requests per 60 seconds). Resets on container restart — this is abuse prevention, not a security guarantee.
