# Environment Variable Reference

Complete reference of user-managed variables per Railway service. Variables listed here can be synced via `./scripts/railway_env.sh`. Variables NOT listed (RAILWAY_*, DB_* on ixora, RAG_API_URL, etc.) are Railway-managed or static infrastructure — never sync them.

## [api] — ixora

| Variable | Required | Default | Purpose |
|----------|----------|---------|---------|
| `ANTHROPIC_API_KEY` | Yes | — | Claude API access |
| `DB2i_HOST` | Yes | — | IBM i hostname (the API opens jobs in-process over Mapepire) |
| `DB2i_USER` | Yes | — | IBM i user profile |
| `DB2i_PASS` | Yes | — | IBM i password |
| `DB2_PORT` | No | `8076` | Mapepire port |
| `DB2i_JDBC_OPTIONS` | No | `access=read call` | JDBC properties for every IBM i job; the default is the read-only floor |
| `LOG_LEVEL` | No | `ERROR` | API + uvicorn log level (uppercase) |
| `AUTH_ENABLED` | No | — | Enable API key authentication |
| `AUTH_MASTER_KEY` | No | — | Admin API key (registered on first boot) |
| `AUTH_ENCRYPTION_KEY` | No | — | Fernet key for credential encryption |
| `MCP_AUTH_MODE` | No | — | `ibmi` for per-user IBM i connections (requires `AUTH_ENCRYPTION_KEY`) |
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

**ixora:** `AGENTOS_APP`, `DB_DATABASE`, `DB_DRIVER`, `DB_HOST`, `DB_PASS`, `DB_PORT`, `DB_USER`, `PORT`, `RAG_API_URL`, `RAILWAY_DOCKERFILE_PATH`, `RUNTIME_ENV`, `WAIT_FOR_DB`

**rag-api:** `LOG_LEVEL`, `MODEL_PATH`, `OPENSEARCH_HOST`, `OPENSEARCH_INDEX`, `OPENSEARCH_PORT`, `RAILWAY_DOCKERFILE_PATH`

**pgvector:** All variables (Railway-managed database)
