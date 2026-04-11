# External Integrations

**Analysis Date:** 2026-04-11

## APIs & External Services

**LLM Providers:**
- Anthropic Claude - Primary agent reasoning
  - SDK: `anthropic` Python package
  - Auth: `ANTHROPIC_API_KEY` env var
  - Models: claude-sonnet-4-6 (default agent), claude-haiku-4-5 (teams)
  - Config: `agents/config.py`, `IXORA_AGENT_MODEL`, `IXORA_TEAM_MODEL`

- OpenAI GPT - Secondary LLM support
  - SDK: `openai` Python package
  - Auth: `OPENAI_API_KEY` env var
  - Models: Used for embeddings (`text-embedding-3-small`)
  - Config: `IXORA_EMBEDDING_PROVIDER`, `IXORA_EMBEDDING_MODEL`

- Google Gemini - Alternative LLM provider
  - SDK: `google-genai` Python package
  - Auth: `GOOGLE_API_KEY` env var
  - Purpose: Multi-provider model redundancy

- Ollama Local LLM - On-premise fallback
  - SDK: `ollama` Python package
  - Auth: None (local HTTP)
  - Connection: `OLLAMA_HOST` env var (default: `http://host.docker.internal:11434`)
  - Purpose: Offline capability for sensitive deployments

**Web Search & Research:**
- Exa Search - Premium web research MCP
  - MCP URL: `https://mcp.exa.ai/mcp?exaApiKey={EXA_API_KEY}&tools=web_search_exa,...`
  - Auth: `EXA_API_KEY` env var
  - Tools: web_search_exa, get_code_context_exa, company_research_exa, crawling_exa, people_search_exa
  - Used by: Agents that need current information beyond training data
  - Config: `agents/config.py` (EXA_MCP_URL)

- DuckDuckGo Search - Free fallback search
  - SDK: `duckduckgo-search` Python package
  - Auth: None (public)
  - Purpose: No-cost alternative when Exa unavailable

**Slack Integration:**
- Slack Workspace API
  - SDK: `slack-sdk` Python package
  - Auth: `SLACK_TOKEN` env var (optional)
  - Features: send messages, threads, list channels, get history
  - Tool Factory: `slack_tools()` in `agents/utils/toolsets.py`
  - Used by: Communication agents, notifications

## Data Storage

**Primary Database:**
- PostgreSQL 18
  - Connection: `postgresql+psycopg://user:pass@host:port/database`
  - Config: `DB_HOST`, `DB_USER`, `DB_PASS`, `DB_DATABASE`, `DB_PORT` (default 5432)
  - ORM: SQLAlchemy 2.0.46
  - Adapter: psycopg 3.3.3 (with binary wheels)
  - Tables: api_keys, system_connections, vector embeddings

**Vector Extension:**
- pgvector 0.4.2 (PostgreSQL extension)
  - Purpose: Vector similarity search for embeddings
  - Used by: RAG (Retrieval Augmented Generation) knowledge agents
  - Config: Enabled in docker-compose DB image (agnohq/pgvector:18)

**Embedded Vector Storage:**
- None - All embeddings stored in PostgreSQL pgvector tables

**IBM i System Data:**
- DB2i (on-premises IBM i database)
  - Connection: Via ibmi-mcp-server
  - Access Method: REST MCP endpoint on IBM i system
  - Tools: SQL execution, job inquiry, system config queries

**File Storage:**
- Local filesystem within containers
  - Data dir: `/data` volume mount (agentos-data)
  - User tools: `/data/user_tools` (agent builder output)
  - Config: Environment variable `DATA_DIR`, `IXORA_USER_TOOLS_DIR`

## Authentication & Identity

**API Key Authentication:**
- Custom implementation in `auth/service.py`, `auth/middleware.py`
- Method: `Authorization: Bearer <api_key>` header
- Storage: api_keys table in PostgreSQL (hashed with sha256)
- Fallback: `OS_SECURITY_KEY` env var (legacy single token)
- Middleware: `APIKeyAuthMiddleware` (Starlette)
- Config: `AUTH_ENABLED` env var (default: false)

**IBM i System Authentication (Multi-User Mode):**
- Mode: `MCP_AUTH_MODE=ibmi` enables per-connection per-user auth
- Flow:
  1. Fetch IBM i MCP server's RSA public key (`GET /api/v1/auth/public-key`)
  2. Encrypt IBM i credentials with AES-256-GCM
  3. Wrap AES key with RSA (OAEP padding)
  4. Exchange encrypted credentials for Bearer token (`POST /api/v1/auth`)
  5. Token cached per connection with proactive refresh at 80% lifetime
- Implementation: `auth/mcp_tokens.py` (MCPTokenManager)
- Credentials Storage: `system_connections` table (encrypted)
- Connection Management: `auth/connections.py` (ConnectionsService)

**IBM i Credentials:**
- Encryption: AES-256-GCM (cryptography library)
- Table: system_connections
  - Fields: id, api_key_id, name, host, port, ibmi_user (encrypted), ibmi_password (encrypted)
  - One-to-many: Each API key can have multiple IBM i system connections
  - Default connection per API key supported

## Monitoring & Observability

**Error Tracking:**
- Sentry 2.53.0
  - Purpose: Exception tracking and performance monitoring
  - SDK: `sentry-sdk` Python package
  - Config: Via SENTRY_DSN env var (optional)

**Distributed Tracing:**
- OpenTelemetry (OTEL) instrumentation
  - SDK: `opentelemetry-api`, `opentelemetry-sdk`
  - Instrumentation: `opentelemetry-instrumentation`, `openinference-instrumentation-agno`
  - Purpose: Track agent execution, tool calls, LLM requests
  - Exporter: Configurable (default to console)

**Logging:**
- Python logging module (stdlib)
- Log level: Configurable via environment
- Framework integration: Agno logs to Python logger
- Rich formatting: Optional rich terminal output

**Health Checks:**
- FastAPI `/health` endpoint (Uvicorn standard)
- Docker compose healthchecks for all services
- IBM i MCP server: `/healthz` endpoint

## CI/CD & Deployment

**Hosting:**
- Docker Compose (multi-container local/single-host)
- Railway (cloud deployment)
- GHCR (GitHub Container Registry) - Image storage
  - API image: `ghcr.io/ibmi-agi/ixora-api:${IXORA_VERSION:-latest}`
  - UI image: `ghcr.io/ibmi-agi/ixora-ui:${IXORA_VERSION:-latest}`
  - MCP server image: `ghcr.io/ibmi-agi/ixora-mcp-server:${IXORA_VERSION:-latest}`

**CI Pipeline:**
- GitHub Actions (implicit - images pushed to GHCR)
- Pre-built images (no source needed for docker-compose deployment)

**Deployment Profiles:**
- Full (all agents, teams, workflows) - default
- SQL-Services (database performance focus)
- Security (security assessment workflow)
- Knowledge (RAG only, lightest)

## Environment Configuration

**Required env vars (Minimal Setup):**
- `ANTHROPIC_API_KEY` - Claude API key (recommended)
- `DB_HOST` - PostgreSQL hostname
- `DB_USER`, `DB_PASS` - Database credentials
- `MCP_URL` - IBM i MCP server HTTP endpoint

**Optional env vars:**
- `OPENAI_API_KEY` - For embeddings or secondary LLM
- `GOOGLE_API_KEY` - For Gemini support
- `EXA_API_KEY` - For premium web search
- `SLACK_TOKEN` - For Slack integration
- `OLLAMA_HOST` - For local LLM fallback
- `SENTRY_DSN` - For error tracking
- `IXORA_AGENT_MODEL`, `IXORA_TEAM_MODEL` - Override default models
- `MCP_AUTH_MODE` - Set to `ibmi` for multi-user per-connection auth
- `AUTH_ENABLED` - Set to `true` to require API keys
- `IXORA_ENABLE_BUILDER` - Enable local agent builder

**Secrets Location:**
- Local: `.env` file (git-ignored)
- Docker Compose: `deploy/.env` (copy from `.env.example`)
- Railway: Via Railway dashboard environment variables
- Kubernetes: Via secrets (not currently used)

## Webhooks & Callbacks

**Incoming:**
- None currently defined
- FastAPI structured for webhook receivers if needed

**Outgoing:**
- Slack message posting (one-way notifications)
- MCP callbacks (agent tools → IBM i system commands)
- No external webhook delivery currently active

---

*Integration audit: 2026-04-11*
