# Environment Variable Reference

Complete reference of user-managed variables per Railway service. Variables listed here can be synced via `./scripts/railway_env.sh`. Variables NOT listed (RAILWAY_*, DB_* on ixora, MCP_URL, etc.) are Railway-managed or static infrastructure — never sync them.

## [mcp] — ibmi-mcp-server

| Variable | Required | Default | Purpose |
|----------|----------|---------|---------|
| `DB2i_HOST` | Yes | — | IBM i hostname |
| `DB2i_USER` | Yes | — | IBM i user profile |
| `DB2i_PASS` | Yes | — | IBM i password |
| `DB2_PORT` | No | `8076` | Mapepire port |
| `LOG_LEVEL` | No | `error` | MCP server log level (lowercase) |
| `MCP_AUTH_MODE` | No | — | Set to `ibmi` for multi-user auth |
| `IBMI_HTTP_AUTH_ENABLED` | No | — | `true` when MCP_AUTH_MODE=ibmi |
| `IBMI_AUTH_KEY_ID` | No | `ixora` | Key ID for token verification (must match api) |
| `IBMI_AUTH_ALLOW_HTTP` | No | — | Allow HTTP auth (no TLS requirement) |
| `IBMI_AUTH_PRIVATE_KEY_B64` | No | — | Base64-encoded RSA private key |
| `IBMI_AUTH_PUBLIC_KEY_B64` | No | — | Base64-encoded RSA public key |

## [api] — ixora

| Variable | Required | Default | Purpose |
|----------|----------|---------|---------|
| `ANTHROPIC_API_KEY` | Yes | — | Claude API access |
| `LOG_LEVEL` | No | `ERROR` | API + uvicorn log level (uppercase) |
| `AUTH_ENABLED` | No | — | Enable API key authentication |
| `AUTH_MASTER_KEY` | No | — | Admin API key (registered on first boot) |
| `AUTH_ENCRYPTION_KEY` | No | — | Fernet key for credential encryption |
| `MCP_AUTH_MODE` | No | — | `ibmi` for per-user credential exchange (must match mcp) |
| `IBMI_AUTH_KEY_ID` | No | `ixora` | Key ID (must match mcp) |
| `CORS_ORIGINS` | No | — | Comma-separated allowed origins |
| `OPENAI_API_KEY` | No | — | OpenAI for embeddings |
| `EXA_API_KEY` | No | — | Exa web research |
| `SLACK_TOKEN` | No | — | Slack integration |

## [system-ui] — system-ui

| Variable | Required | Default | Purpose |
|----------|----------|---------|---------|
| `VITE_API_URL` | Yes | — | API URL (build-time, baked into SPA) |
| `IXORA_URL` | No | — | API domain (without protocol) |

## [opensearch] — opensearch

| Variable | Required | Default | Purpose |
|----------|----------|---------|---------|
| `OPENSEARCH_JAVA_OPTS` | No | — | JVM heap (e.g., `-Xms4g -Xmx4g`) |
| `KB_URL` | No | — | Knowledge base snapshot download URL |
| `GITHUB_TOKEN` | No | — | Token for private KB downloads |

## Static variables (set by railway_up.sh — do NOT sync)

These are set once during initial deployment and should not be changed via env sync:

**ixora:** `AGENTOS_APP`, `DB_DATABASE`, `DB_DRIVER`, `DB_HOST`, `DB_PASS`, `DB_PORT`, `DB_USER`, `MCP_URL`, `MCP_UPSTREAM_URL`, `PORT`, `RAG_API_URL`, `RAILWAY_DOCKERFILE_PATH`, `RUNTIME_ENV`, `WAIT_FOR_DB`

**ibmi-mcp-server:** `IBMI_AUTH_PRIVATE_KEY_PATH`, `IBMI_AUTH_PUBLIC_KEY_PATH`, `IBMI_ENABLE_DEFAULT_TOOLS`, `IBMI_ENABLE_EXECUTE_SQL`, `MCP_RATE_LIMIT_ENABLED`, `MCP_RATE_LIMIT_MAX_REQUESTS`, `MCP_RATE_LIMIT_WINDOW_MS`, `MCP_SESSION_MODE`, `MCP_TRANSPORT_TYPE`, `PORT`, `RAILWAY_DOCKERFILE_PATH`, `TOOLS_YAML_PATH`, `YAML_ALLOW_DUPLICATE_SOURCES`

**rag-api:** `LOG_LEVEL`, `MODEL_PATH`, `OPENSEARCH_HOST`, `OPENSEARCH_INDEX`, `OPENSEARCH_PORT`, `RAILWAY_DOCKERFILE_PATH`

**pgvector:** All variables (Railway-managed database)
