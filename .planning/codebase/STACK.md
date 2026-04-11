# Technology Stack

**Analysis Date:** 2026-04-11

## Languages

**Primary:**
- Python 3.12+ - Backend API server, agents, workflows, and CLI tools
- TypeScript 5.7+ - Frontend UIs and type-safe development

**Secondary:**
- JavaScript/Node.js 20 - Package management, build tooling, IBM i MCP server
- YAML - Configuration (deployment, app config, models, agent definitions)

## Runtime

**Environment:**
- Python 3.12 slim-bookworm (Docker)
- Node.js 20 (for IBM i MCP server CLI and frontend builds)

**Package Manager:**
- uv - Python dependency management (optimized, fast installation)
  - Lockfile: `requirements.txt` (auto-generated from `pyproject.toml`)
  - Heavy dependencies cached separately: `requirements-heavy.txt`
- pnpm - Node.js monorepo package manager (frontend projects)
  - Lockfile: `pnpm-lock.yaml` (in carbon-ui and system-ui)
- npm - Global tool installation (for IBM i MCP server)

## Frameworks

**Core API:**
- FastAPI 0.129.0 - HTTP API framework with automatic OpenAPI docs
- Starlette - ASGI middleware and request/response handling
- Uvicorn 0.41.0 - ASGI application server

**Agent Framework:**
- Agno 2.5.9 - Agentic AI framework for building agents, teams, workflows
- Agno Infra 1.1.1 - Infrastructure utilities for agents

**Frontend (carbon-ui):**
- Next.js 16.2.1 - React SSR framework with API routes
- React 18.3.1 - UI library
- IBM Carbon Design System 2.85.0 - Enterprise UI components
  - @carbon/react 1.103.0 - React components
  - @carbon/ibm-products 2.85.0 - Product-specific components
  - @carbon/icons-react 11.57.0 - Icon library

**Frontend (system-ui):**
- Vite 6.2.0 - Lightweight build tool
- React 19.0.0 - UI library
- React Router 7.3.0 - Client-side routing
- Tailwind CSS 4.0.14 - Utility-first CSS framework
- Radix UI - Unstyled, accessible component primitives

**Testing:**
- pytest - Python test framework
- vitest/jest - Configurable via project setup

**Build/Dev:**
- TypeScript 5.7.3 - Static type checking for JavaScript
- ESLint 9.21.0 - JavaScript/TypeScript linting
- Ruff 0.x - Python linting and code formatting (88-char line length)
- mypy - Python static type checker

## Key Dependencies

**Critical - AI/LLM Integration:**
- anthropic >= 0.82.0 - Anthropic Claude API client
- openai >= 2.21.0 - OpenAI API client for GPT and embeddings
- google-genai >= 1.68.0 - Google Gemini API
- ollama >= 0.6.1 - Local LLM support via Ollama

**Critical - MCP (Model Context Protocol):**
- mcp == 1.26.0 - MCP protocol client library
- fastmcp >= 3.0.0 - FastAPI-based MCP server implementation
- @ibm/ibmi-mcp-server (npm) - IBM i system MCP server CLI + tools

**Critical - Database & ORM:**
- SQLAlchemy 2.0.46 - SQL ORM and database abstraction
- psycopg 3.3.3 - PostgreSQL adapter
- pgvector 0.4.2 - PostgreSQL vector extension support (embeddings)
- psycopg-binary - Pre-compiled psycopg for faster builds

**Infrastructure:**
- pydantic 2.12.5 - Data validation and settings management
- pydantic-settings 2.13.1 - Environment variable configuration
- python-dotenv 1.2.1 - .env file loading

**Tracing & Observability:**
- opentelemetry-api 1.39.1 - Observability instrumentation API
- opentelemetry-sdk 1.39.1 - OTEL SDK implementation
- opentelemetry-instrumentation 0.60b1 - Automatic instrumentation
- openinference-instrumentation-agno 0.1.28 - Agno-specific OTEL tracing
- sentry-sdk 2.53.0 - Error tracking and performance monitoring

**External Integrations:**
- slack-sdk 3.40.1 - Slack workspace API client
- duckduckgo-search 8.1.1 - Web search capability
- a2a-sdk >= 0.3.25 - Agent-to-Agent communication framework

**HTTP & Async:**
- httpx 0.28.1 - Modern async HTTP client
- aiofile 3.9.0 - Async file I/O
- websockets 16.0 - WebSocket protocol

**Security & Encryption:**
- cryptography 46.0.5 - Cryptographic primitives (RSA, AES-256-GCM)
- authlib 1.6.8 - Authentication library
- PyJWT 2.11.0 - JWT token handling

**Utilities:**
- pyyaml 6.0.3 - YAML parsing for config files
- rich 14.3.2 - Terminal output formatting
- click 8.3.1 - CLI argument parsing
- typer 0.24.0 - Modern CLI framework
- tenacity 9.1.4 - Retry logic with backoff
- numpy 2.4.2 - Numerical computing (for vectorization)

## Configuration

**Environment:**
- Configured via environment variables with fallback defaults
- `.env` file loading via python-dotenv
- Config files: `agents/config.py` (centralized env parsing), `agent_models.yaml`
- Three deployment profiles:
  - `full` - All agents, teams, workflows, knowledge (default)
  - `sql-services` - SQL Services agent for queries and performance
  - `security` - Security agent, team, and assessment workflow
  - `knowledge` - Knowledge agent only (lightest)

**Critical Environment Variables:**
- `ANTHROPIC_API_KEY` - Claude API key
- `OPENAI_API_KEY` - GPT and embedding models
- `GOOGLE_API_KEY` - Gemini API
- `SLACK_TOKEN` - Slack integration (optional)
- `EXA_API_KEY` - Exa web search (optional)
- `DB_HOST`, `DB_USER`, `DB_PASS`, `DB_DATABASE` - PostgreSQL connection
- `MCP_URL` - IBM i MCP server endpoint (default: `http://ibmi-mcp-server:3010/mcp`)
- `IXORA_AGENT_MODEL` - Primary agent model (default: `anthropic:claude-sonnet-4-6`)
- `IXORA_TEAM_MODEL` - Team coordination model (default: `anthropic:claude-haiku-4-5`)
- `IXORA_EMBEDDING_MODEL` - Embedding model (default: `text-embedding-3-small`)
- `IXORA_EMBEDDING_PROVIDER` - Embedding provider (default: `openai`)
- `MCP_AUTH_MODE` - Auth type: `none` or `ibmi` (multi-user per-connection auth)
- `AUTH_ENABLED` - Enable API key authentication (default: `false`)

**Build Configuration:**
- `pyproject.toml` - Python project metadata, dependencies, tool settings
- `tsconfig.json` - TypeScript configuration (in both frontend projects)
- `next.config.ts` - Next.js build configuration (carbon-ui)
- Linting: `.eslintrc` configuration in system-ui (ESLint 9)
- Formatting: Ruff (88-char line length) for Python

## Platform Requirements

**Development:**
- Python 3.12+
- Node.js 20+
- PostgreSQL 12+ (local or container)
- Docker & Docker Compose (recommended)
- MCP-compatible tools (IBM i MCP server)

**Production:**
- Docker (multi-stage builds optimize for amd64 and ppc64le)
- PostgreSQL 18 with pgvector extension
- IBM i system accessible via HTTP (for DB2i connection)
- 3 services: api (Python/FastAPI), ui (Next.js), ibmi-mcp-server (Node.js)
- Optional: Ollama for local LLM fallback

---

*Stack analysis: 2026-04-11*
