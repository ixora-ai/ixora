# CLAUDE.md

## Project Overview

Ixora is a multi-agent AI platform for IBM i systems built on **Agno AgentOS**. Specialized agents handle security auditing, database queries, system health, work management, and more — coordinated by teams and backed by a learning system.

Stack: Python 3.12+ (FastAPI/AgentOS) · Next.js 16 frontend (IBM Carbon) · PostgreSQL + pgvector · IBM i MCP server · Docker Compose.

## Workflow Rules

1. **Validate before done** — after any Python change, run `uv run ruff check .` and `uv run mypy . --config-file pyproject.toml`
2. **Restart Docker after code changes** — `docker compose restart agentos-api` (uvicorn reload is unreliable for new files, import changes, or startup modules)
3. **Always use `uv run`** for Python commands — never bare `python`, `ruff`, `mypy`
4. **Use `gh` CLI** for all GitHub operations — never MCP GitHub tools or raw API
5. **After editing `tools/*.yaml`** — run `uv run python parse_mcp_tools.py` to regenerate `tools/toolsets.json`

## Commands

```bash
# Docker (primary workflow)
docker compose up -d                  # Start core stack
docker compose restart agentos-api    # Pick up code changes
docker compose down                   # Stop all

# Code quality
uv run ruff check .                          # Lint
uv run mypy . --config-file pyproject.toml   # Type check
./scripts/format.sh                          # Auto-format

# Tool pipeline
uv run python parse_mcp_tools.py             # Regenerate toolsets.json

# Local dev (without Docker)
uv run python -m app.main                    # API server
uv run python cli.py --agent text2sql        # Agent REPL
```

## Architecture

```
carbon-ui (:3000) → agentos-api (:8000) → ibmi-mcp-server (:3010) → IBM i
                          ↕                         ↕
                     agentos-db (:5432)     tools/*.yaml → toolsets.json
```

### Component Model

Four component kinds: **agents**, **teams**, **workflows**, **knowledge**. All declared in `app/registry.py` — the single source of truth for module paths, export names, and dependencies.

At startup, `app/factory.py` reads `app/config/deployments/full.yaml`, resolves dependencies via `app/deployment.py`, and loads components with `importlib`.

**Agent IDs are extracted via AST** — `AGENT_ID` must be a simple string assignment at module level.

### Agent Pattern

Every agent follows a two-variant pattern (reference: `agents/system_health.py`):

1. **Main agent** — registered in AgentOS, has `AGENT_ID`
2. **Team member** — `Agent.deep_copy()`, model swapped to Haiku, `id=None`

Key building blocks:
- `AGENT_ID` — deployment key, simple string at module level
- `build_instructions(GUARDRAILS, FORMATTING, ..., agent_id=AGENT_ID)` — composes shared blocks with mission from `agents/instructions/{AGENT_ID}.md`
- `mcp_tools(["performance", "daily_health"])` — resolves toolset names into MCP connections
- `collect_tools(mcp_tools(...), exa_tools())` — aggregates tools, filters `None`
- `get_agent_learning(Namespace.HEALTH)` — domain-namespaced learning

### Tool Pipeline

`tools/*.yaml` → `parse_mcp_tools.py` → `tools/toolsets.json` → `mcp_tools()` → MCPTools → `ibmi-mcp-server:3010`

### Model Configuration

Three-tier priority: `agent_models.yaml` per-agent overrides → env vars (`IXORA_AGENT_MODEL`, `IXORA_TEAM_MODEL`) → hardcoded defaults (`claude-sonnet-4-6`, `claude-haiku-4-5`).

### Registry Lists

When adding an agent to `app/registry.py`:
- `_STANDALONE_AGENT_MODULES` — no auto-injected dependencies (most agents)
- `_IBMI_AGENT_MODULES` — auto-injects `ibmi-knowledge` + `security-knowledge`
- `_RAG_AGENT_MODULES` — auto-injects `ibmi-knowledge`

## Documentation

Detailed docs in [`docs/`](docs/):

| Document | Focus |
|----------|-------|
| [`docs/architecture.md`](docs/architecture.md) | Services, model config, tool pipeline, storage |
| [`docs/agents.md`](docs/agents.md) | Agent pattern, shared blocks, inventory |
| [`docs/teams.md`](docs/teams.md) | Team coordination, routing rules |
| [`docs/registry.md`](docs/registry.md) | Agno Registry, MCP rehydration |
| [`docs/agent-builder.md`](docs/agent-builder.md) | Agent builder, IBM i CLI toolkit, YAML tools |
| [`docs/deployment.md`](docs/deployment.md) | Registry, dependency resolution, YAML config |
| [`docs/docker-guide.md`](docs/docker-guide.md) | Docker/Podman setup, profiles |
| [`docs/learning.md`](docs/learning.md) | Shared knowledge + agent learning |
| [`docs/knowledge.md`](docs/knowledge.md) | Curated knowledge bases |
| [`auth/README.md`](auth/README.md) | API keys, multi-user auth |

## Conventions

- **Line length**: 88 characters (ruff + mypy in `pyproject.toml`)
- **MCP URL**: `http://ibmi-mcp-server:3010/mcp` in Docker; `cli.py` auto-overrides to `http://localhost:3010/mcp`
- **`.project/`**: Gitignored scratch space for drafts and generated artifacts

The `_archive/` directory contains experimental agents not in the main inventory.

<!-- GSD:project-start source:PROJECT.md -->
## Project

**Ixora**

Ixora is AgentOS for IBM i — an agent runtime designed to allow AI agents to safely operate enterprise systems. Specialized agents handle security auditing, database queries, system health, work management, and knowledge assistance, coordinated by teams and workflows and connected to IBM i through the MCP server. The platform is delivered as containerized services managed by the `ixora` CLI.

**Core Value:** An agent runtime that allows AI agents to safely operate enterprise systems within IBM i's governed environment — inheriting the platform's native security boundaries, audit infrastructure, and integrated data access.

### Constraints

- **Private distribution**: All images and agent code are private, distributed via GHCR with token authentication
- **Multi-architecture**: Images must build for amd64, arm64, and ppc64le
- **IBM i connectivity**: Agents connect to IBM i systems via HTTP through the MCP server — requires network access to target systems
- **Model provider flexibility**: Must support Anthropic, OpenAI, Google, and Ollama — customers choose their provider
<!-- GSD:project-end -->

<!-- GSD:stack-start source:codebase/STACK.md -->
## Technology Stack

## Languages
- Python 3.12+ - Backend API server, agents, workflows, and CLI tools
- TypeScript 5.7+ - Frontend UIs and type-safe development
- JavaScript/Node.js 20 - Package management, build tooling, IBM i MCP server
- YAML - Configuration (deployment, app config, models, agent definitions)
## Runtime
- Python 3.12 slim-bookworm (Docker)
- Node.js 20 (for IBM i MCP server CLI and frontend builds)
- uv - Python dependency management (optimized, fast installation)
- pnpm - Node.js monorepo package manager (frontend projects)
- npm - Global tool installation (for IBM i MCP server)
## Frameworks
- FastAPI 0.129.0 - HTTP API framework with automatic OpenAPI docs
- Starlette - ASGI middleware and request/response handling
- Uvicorn 0.41.0 - ASGI application server
- Agno 2.5.9 - Agentic AI framework for building agents, teams, workflows
- Agno Infra 1.1.1 - Infrastructure utilities for agents
- Next.js 16.2.1 - React SSR framework with API routes
- React 18.3.1 - UI library
- IBM Carbon Design System 2.85.0 - Enterprise UI components
- Vite 6.2.0 - Lightweight build tool
- React 19.0.0 - UI library
- React Router 7.3.0 - Client-side routing
- Tailwind CSS 4.0.14 - Utility-first CSS framework
- Radix UI - Unstyled, accessible component primitives
- pytest - Python test framework
- vitest/jest - Configurable via project setup
- TypeScript 5.7.3 - Static type checking for JavaScript
- ESLint 9.21.0 - JavaScript/TypeScript linting
- Ruff 0.x - Python linting and code formatting (88-char line length)
- mypy - Python static type checker
## Key Dependencies
- anthropic >= 0.82.0 - Anthropic Claude API client
- openai >= 2.21.0 - OpenAI API client for GPT and embeddings
- google-genai >= 1.68.0 - Google Gemini API
- ollama >= 0.6.1 - Local LLM support via Ollama
- mcp == 1.26.0 - MCP protocol client library
- fastmcp >= 3.0.0 - FastAPI-based MCP server implementation
- @ibm/ibmi-mcp-server (npm) - IBM i system MCP server CLI + tools
- SQLAlchemy 2.0.46 - SQL ORM and database abstraction
- psycopg 3.3.3 - PostgreSQL adapter
- pgvector 0.4.2 - PostgreSQL vector extension support (embeddings)
- psycopg-binary - Pre-compiled psycopg for faster builds
- pydantic 2.12.5 - Data validation and settings management
- pydantic-settings 2.13.1 - Environment variable configuration
- python-dotenv 1.2.1 - .env file loading
- opentelemetry-api 1.39.1 - Observability instrumentation API
- opentelemetry-sdk 1.39.1 - OTEL SDK implementation
- opentelemetry-instrumentation 0.60b1 - Automatic instrumentation
- openinference-instrumentation-agno 0.1.28 - Agno-specific OTEL tracing
- sentry-sdk 2.53.0 - Error tracking and performance monitoring
- slack-sdk 3.40.1 - Slack workspace API client
- duckduckgo-search 8.1.1 - Web search capability
- a2a-sdk >= 0.3.25 - Agent-to-Agent communication framework
- httpx 0.28.1 - Modern async HTTP client
- aiofile 3.9.0 - Async file I/O
- websockets 16.0 - WebSocket protocol
- cryptography 46.0.5 - Cryptographic primitives (RSA, AES-256-GCM)
- authlib 1.6.8 - Authentication library
- PyJWT 2.11.0 - JWT token handling
- pyyaml 6.0.3 - YAML parsing for config files
- rich 14.3.2 - Terminal output formatting
- click 8.3.1 - CLI argument parsing
- typer 0.24.0 - Modern CLI framework
- tenacity 9.1.4 - Retry logic with backoff
- numpy 2.4.2 - Numerical computing (for vectorization)
## Configuration
- Configured via environment variables with fallback defaults
- `.env` file loading via python-dotenv
- Config files: `agents/config.py` (centralized env parsing), `agent_models.yaml`
- Three deployment profiles:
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
- `pyproject.toml` - Python project metadata, dependencies, tool settings
- `tsconfig.json` - TypeScript configuration (in both frontend projects)
- `next.config.ts` - Next.js build configuration (carbon-ui)
- Linting: `.eslintrc` configuration in system-ui (ESLint 9)
- Formatting: Ruff (88-char line length) for Python
## Platform Requirements
- Python 3.12+
- Node.js 20+
- PostgreSQL 12+ (local or container)
- Docker & Docker Compose (recommended)
- MCP-compatible tools (IBM i MCP server)
- Docker (multi-stage builds optimize for amd64 and ppc64le)
- PostgreSQL 18 with pgvector extension
- IBM i system accessible via HTTP (for DB2i connection)
- 3 services: api (Python/FastAPI), ui (Next.js), ibmi-mcp-server (Node.js)
- Optional: Ollama for local LLM fallback
<!-- GSD:stack-end -->

<!-- GSD:conventions-start source:CONVENTIONS.md -->
## Conventions

## Overview
- **Backend (Python)**: FastAPI with SQLAlchemy, Agno agents, MCP tools
- **Frontend (TypeScript/React)**: Next.js with Carbon Design System
## Python Conventions
### Naming Patterns
- Snake case: `auth_service.py`, `mcp_tokens.py`, `lazy_mcp.py`
- Test files: `test_auth.py`, `test_deployment_config.py`, `test_tool_yaml.py`
- Snake case: `generate_key()`, `verify_key()`, `get_engine()`, `resolve_mcp_connection()`
- Private module functions: Leading underscore `_lazy_init()`, `_resolve_mcp_connection()`, `_ensure_table()`
- Constants: Uppercase with underscores: `KEY_PREFIX`, `KEY_BYTE_LENGTH`, `DEFAULT_SCOPES`, `EXEMPT_PATHS`, `_CREATE_TABLE_SQL`
- PascalCase: `AuthService`, `RateLimiter`, `LazyMCPTools`, `APIKeyAuthMiddleware`, `ConnectionsService`
- Snake case: `api_key_id`, `conn_svc`, `token_manager`, `auth_header`, `client_ip`
- Private/internal: Leading underscore: `_last_touch`, `_initialized`, `_os_security_key`, `_conn_service`
- Full forward references in annotations: `from __future__ import annotations` at top of file (used throughout)
- TYPE_CHECKING blocks for circular imports: `if TYPE_CHECKING: from auth.connections import ConnectionsService`
- Union types: Use `|` syntax (PEP 604) not `Union[]`: `Engine | None`, `dict[str, Any]`
- Optional: Use `X | None` not `Optional[X]`
### Code Style
- Line length: 88 characters (configured in `pyproject.toml`: `[tool.ruff] line-length = 88`)
- Tool: Ruff (linter + formatter)
- Configuration: `pyproject.toml` lines 55-60
- Absolute imports preferred: `from auth.service import AuthService` not relative paths
- Module-level imports, not inline (except for conditional `TYPE_CHECKING` blocks)
- Explicit imports, not star imports (except `__init__.py` which has F401/F403 exemption in `pyproject.toml`)
### Error Handling
- Try/except for expected failure modes
- Log exceptions at appropriate level (info for expected, error for unexpected)
- Return user-safe error messages (never expose internals)
- Re-raise only for truly exceptional conditions
- Catch exceptions to prevent cascade failures
- Log with context (file, operation, key details)
- Return safe default or error message string
- Never swallow exceptions without logging
### Logging
- Module-level logger: `logger = logging.getLogger(__name__)` (see `auth/middleware.py` line 42)
- Info level: `logger.info("auth_success key_prefix=%s ...", key_meta.get("key_prefix"))`
- Warning level: `logger.warning("Rate limit exceeded: ip=%s path=%s", client_ip, path)`
- Error level: `logger.error(f"Semantic search failed: {str(e)}")`
- Exception level: `logger.exception("Failed message")` (auto-includes traceback)
- Use %-formatting for sensitive logs: `"ip=%s path=%s"` with params (avoids f-strings with secrets)
- Include context: don't just log the error, log what operation was happening
### Comments and Docstrings
- Triple-quoted docstring immediately after `"""[module description]"""` line
- Explains what the module does, not how
- Example from `auth/middleware.py` (lines 1-12):
- Docstring immediately after class declaration
- Describes responsibilities and key behavior
- Example from `auth/middleware.py` lines 69-82:
- Present for public functions, optional for private
- First line: one-sentence summary
- Args section with types and descriptions
- Returns section if function returns a value
- Example from `agents/utils/lazy_mcp.py` lines 22-30:
- Rare, only for non-obvious logic
- Typically above problematic lines, not to the right
- Example from `auth/middleware.py` line 28: `# Starlette LIFO: last added runs first. CORS must wrap auth so 401s get headers.`
- Use comment blocks to organize code within classes/modules
- Example from `auth/middleware.py` lines 69-71:
### Function Design
- Aim for <50 lines per function (pragmatic, not dogmatic)
- Break out helpers for complex control flow
- Example: `_resolve_mcp_connection()` in `auth/middleware.py` is ~95 lines but clearly structured with comments
- Use keyword-only args where appropriate: `def get_model(model_id: str | None = None, *, agent_id: str | None = None, team: bool = False)`
- Max 3-4 positional params before using `*` (seen in `auth/connections.py`)
- Return tuple instead of modifying args
- Return None only for void operations
- Prefer dict/dataclass for multiple return values (used in connection service)
- Example from `auth/rate_limit.py`: returns `(allowed: bool, headers: dict)` tuple
### Module Design
- `__all__` list at module level when defining public API
- Example from `agents/base.py` lines 16-22:
- `__init__.py` imports and re-exports public symbols
- Typically used in package structure (`agents/__init__.py`, `auth/__init__.py`)
- Ruff linter ignores F401/F403 in `__init__.py` per `pyproject.toml`
## TypeScript/React Conventions
### Naming Patterns
- Components: PascalCase with `.tsx`: `EntityTile.tsx`, `StudioPage.tsx`, `StudioPageClient.tsx`
- Types: PascalCase with `.ts`: `knowledge.ts`, `traces.ts`, `os.ts`
- Utilities: camelCase with `.ts`: handled in Next.js app structure
- PascalCase: `function EntityTile()`, `export default function StudioPageClient()`
- PascalCase with Props suffix: `interface EntityTileProps`, `interface KnowledgeContent`
- Example from `carbon-ui/src/components/home/EntityTile.tsx` lines 10-13:
- camelCase with `handle` prefix: `handleTileClick()`, `handleViewConfig()`, `handleChange()`
- Example from `EntityTile.tsx` lines 23-32:
- Type unions: CamelCase with descriptive names: `ContentStatus`, `ContentType`
- Discriminated unions for status types: `'processing' | 'completed' | 'failed'`
- Example from `carbon-ui/src/types/knowledge.ts` lines 1-3:
### Code Style
- Controlled by Next.js defaults (no explicit `.prettierrc` in carbon-ui)
- TypeScript strict mode enabled: `"strict": true` in `tsconfig.json`
- Target: ES2017 per `tsconfig.json`
- Explicit return types on functions: `function handleTileClick(): void`
- Explicit parameter types: `function handleViewConfig(e: React.MouseEvent)`
- Use `|` for unions: `AgentDetails | TeamDetails`
- Use explicit `Record<K, V>` for object maps: `Record<string, unknown>`
- Path aliases configured in `tsconfig.json`: `@/*` maps to `./src/*`
- Use path aliases: `import { EntityTile } from '@/components/home/EntityTile'` not relative paths
- Group imports: React/Next → Carbon UI → types → custom components
- Example from `EntityTile.tsx` lines 1-8:
- Inline styles with CSS variables from Carbon theme
- Example from `EntityTile.tsx` lines 38-44:
### JSX/TSX Conventions
- Mark with `'use client'` directive at top of file (required for hooks)
- Example from `StudioPageClient.tsx` line 1: `'use client'`
- Props interface at top
- Component function
- Internal event handlers with arrow functions or nested functions
- Return JSX
- Example from `EntityTile.tsx` lines 10-129
- Use arrow functions for inline handlers: `onClick={handleTileClick}`
- Use nested function defs for complex logic: `function handleViewConfig(e: React.MouseEvent) { ... }`
- Always call `e.stopPropagation()` when needed
- Ternary for single condition: `{entity.model?.model && <Tag ...>}`
- Never render `false`/`null`/`undefined` directly (safe but verbose)
### Error Handling
- Try/catch in async operations
- Return error state in component state
- Display user-friendly error messages
- Log errors for debugging
### Comments
- Focus on "why" not "what" (code is readable)
- Use comments for non-obvious logic or important flow
- Example from `EntityTile.tsx` line 47: `{/* Header: title + icon */}`
## Linting & Type Checking
### Python
- Line length: 88
- Exclude: `.venv*`
- Per-file ignores: `__init__.py` ignores F401 (unused import) and F403 (wildcard import)
- `check_untyped_defs: true` — require types on all definitions
- `no_implicit_optional: true` — no implicit Optional
- `warn_unused_configs: true` — catch unused mypy config
- `plugins: ["pydantic.mypy"]` — Pydantic integration
- Excluded: `.venv*`, `tmp/`, `tests/`, `_archive/`, `services/`
- Overrides: Ignore missing imports for external packages (pgvector, agno, yaml, etc.)
- Override: Tools RAG module ignores all errors (legacy)
### TypeScript
- Strict mode: `true`
- Source target: ES2017
- Module resolution: bundler
- Path aliases: `@/*` → `./src/*`
- JSX: react-jsx
- Next.js built-in linting (command: `npm run lint`)
- No explicit ESLint or Prettier config (using Next.js defaults)
<!-- GSD:conventions-end -->

<!-- GSD:architecture-start source:ARCHITECTURE.md -->
## Architecture

## Pattern Overview
- **Agent-Centric Design**: Agno framework agents are the primary computational units
- **Component Registry**: YAML-based deployment with dependency resolution for agents, teams, workflows, and knowledge
- **Per-Request Auth**: Multi-user authentication with per-request MCP token resolution via context variables
- **Lazy Tool Connection**: MCP tools defer connection until auth credentials are available
- **FastAPI Gateway**: REST API entry point with middleware-based auth and session management
- **PostgreSQL Storage**: Persistent storage for sessions, runs, learning, and agentic memory
## Layers
- Purpose: REST endpoint for agent execution, session management, and knowledge operations
- Location: `app/main.py`, `app/gateway.py`
- Contains: FastAPI app setup, middleware stack, auth handler integration, route registration
- Depends on: Auth middleware, agent/team/workflow registry, PostgreSQL
- Used by: Frontend (carbon-ui), external clients
- Purpose: API key validation, per-user MCP connection resolution, rate limiting
- Location: `auth/middleware.py`, `auth/service.py`, `auth/connections.py`, `auth/mcp_tokens.py`
- Contains: APIKeyAuthMiddleware, AuthService, ConnectionsService, MCPTokenManager
- Depends on: PostgreSQL (API keys, user connections), RSA+AES encryption
- Used by: Gateway, MCP tool initialization
- Purpose: YAML config parsing, component loading, dependency graph resolution
- Location: `app/registry.py`, `app/deployment.py`, `app/factory.py`
- Contains: Component registry (agents, teams, workflows, knowledge), dependency resolver, dynamic import loader
- Depends on: Agent/team/workflow modules, knowledge base modules
- Used by: AgentOS initialization at startup
- Purpose: Individual agent instances with tools, skills, models, and learning
- Location: `agents/` directory
- Contains: Agent definitions (security_assistant, db_explorer, text2sql, etc.), shared defaults, tool builders
- Depends on: Agno framework, MCP tools, skills, PostgreSQL for storage
- Used by: Teams, workflows, direct agent runs
- Purpose: Multi-agent coordination and orchestration
- Location: `teams/`, `workflows/`
- Contains: Team definitions (ibmi_team), workflow definitions (security_assessment_v2)
- Depends on: Agents, models, instructions, MCP tools
- Used by: API routes for team/workflow execution
- Purpose: MCP tool acquisition with auth-aware connection
- Location: `agents/utils/toolsets.py`, `agents/utils/lazy_mcp.py`
- Contains: Toolset builders (mcp_tools, exa_tools, slack_tools), LazyMCPTools for deferred connection
- Depends on: MCP server, per-request auth tokens
- Used by: Agent/team/workflow instantiation
- Purpose: Persistent learning, skill loading, documentation indexing
- Location: `learnings/`, `knowledge/`, `tools/rag/`
- Contains: Agent learning stores, skill definitions, RAG indexing, knowledge content management
- Depends on: PostgreSQL, OpenSearch/vector storage, embeddings
- Used by: Agents for context enhancement, skill retrieval
- Purpose: PostgreSQL connection management, session/run persistence
- Location: `db/`
- Contains: Engine, session factory, connection URL resolution
- Depends on: PostgreSQL instance
- Used by: All persistent storage operations
- Purpose: User interface for chat, session management, knowledge browsing
- Location: `carbon-ui/`
- Contains: Next.js 16 app, React components, API client, state management (Zustand)
- Depends on: Gateway API, IBM Carbon design system
- Used by: End users
## Data Flow
## Key Abstractions
- Purpose: Represents a single deployable AI agent with specific domain, tools, and instructions
- Examples: `agents/db_explorer.py`, `agents/security_assistant.py`, `agents/text2sql.py`
- Pattern: Module-level Agent instance exported with `AGENT_ID` constant; deep_copy variant for team membership
- Purpose: Coordinates multiple agents in a specific mode (coordinate, hierarchical, round-robin)
- Examples: `teams/ibmi_team.py`
- Pattern: Team wraps agent members via deep_copy to avoid tool/ID conflicts; leader model differs from member model
- Purpose: Multi-step orchestration with conditional branching and agent specialization
- Examples: `workflows/security_assessment.py`
- Pattern: Agno Workflow with Steps and Conditions; each step runs an agent with context from previous steps
- Purpose: IBM i system capabilities exposed as OpenAI-compatible tool schemas
- Examples: `db_utility`, `security_all`, `service_discovery` toolsets
- Pattern: MCPTools wrapper around HTTP or SSE connection; LazyMCPTools defers connection until auth available
- Purpose: Composable directive blocks for agent behavior, guardrails, and domain rules
- Examples: `agents/utils/common.py` (GUARDRAILS, DOMAIN_RULES, SQL_POLICY), `agents/instructions/{agent_id}.md`
- Pattern: Markdown strings or .md files concatenated in agent definitions
- Purpose: Persistent memory of successful/failed patterns to improve future runs
- Examples: `learnings/global_search_store.py`, `learnings/namespaces.py`
- Pattern: Per-agent or team learning store; agents call `learning.add()` to record insights
## Entry Points
- Location: `app/main.py`
- Triggers: HTTP requests to `/agents/{agent_id}/runs`, `/teams/{team_id}/runs`, etc.
- Responsibilities: Route dispatch, session management, streaming responses
- Location: `agents/*.py` (if __name__ == "__main__")
- Triggers: `python -m agents.db_explorer`
- Responsibilities: Direct agent testing without API layer
- Location: `auth/cli.py`, `auth/connections_cli.py`, `scripts/setup_multi_auth.py`
- Triggers: `apikeys`, `connections`, `uv run setup-auth`
- Responsibilities: API key provisioning, connection registration
- Location: `learnings/cli.py`
- Triggers: `learnings` command
- Responsibilities: Learning store inspection and management
## Error Handling
- Auth errors → 401 Unauthorized (APIKeyAuthMiddleware catches invalid keys)
- Deployment config errors → RuntimeError with detailed message (factory.create_agent_os)
- Tool execution errors → Tool returns error dict; agent interprets and reports to user
- MCP connection errors → LazyMCPTools stub triggers lazy connection on first call
- SQL errors → agents/utils/common.py ERROR_HANDLING guidelines; agent suggests fixes
## Cross-Cutting Concerns
- LOG_LEVEL env var controls Agno, team/workflow, and uvicorn log levels
- Per-module loggers use standard Python logging
- Auth middleware validates API key format and hashes against database
- Deployment registry validates all component keys and dependencies before loading
- Agents validate SQL queries before execution (via validate_query tool)
- Tasks requiring confirmation tools explicitly require user approval
- APIKeyAuthMiddleware.dispatch validates Bearer token
- On success, sets request.state.auth_key and context variables (mcp_auth_token, mcp_connection_id)
- Context variables passed to tool header_provider for per-request auth
- SYSTEM_ID and SYSTEM_NAME env vars set in container startup
- Agents append system ID/name to their IDs and display names via `system_agent_id()` and `system_agent_name()`
- Allows multiple parallel deployments without collision
<!-- GSD:architecture-end -->

<!-- GSD:skills-start source:skills/ -->
## Project Skills

| Skill | Description | Path |
|-------|-------------|------|
| ixora-railway | > Manage Ixora's Railway deployment: sync environment variables, redeploy services, upgrade the MCP server, check service health, and troubleshoot failures. Use when the user asks to deploy, redeploy, sync env vars, check Railway status, update the MCP server version, or troubleshoot the Ixora Railway deployment. This skill is Ixora-specific — for general Railway operations, use the use-railway skill instead. | `.claude/skills/ixora-railway/SKILL.md` |
| ixora-release | Create a versioned release of the Ixora project. Use when the user asks to cut a release, tag a version, publish a release, bump the version, or ship a new version of Ixora. Handles version bumping in carbon-ui/package.json and deploy/ixora.sh, git tagging, GitHub release creation with changelog and ixora.sh asset, and Docker image build verification. | `.claude/skills/ixora-release/SKILL.md` |
| use-railway | > Operate Railway infrastructure: create projects, provision services and databases, manage object storage buckets, deploy code, configure environments and variables, manage domains, troubleshoot failures, check status and metrics, and query Railway docs. Use this skill whenever the user mentions Railway, deployments, services, environments, buckets, object storage, build failures, or infrastructure operations, even if they don't say "Railway" explicitly. | `.claude/skills/use-railway/SKILL.md` |
| work-management | "Query, monitor, and analyze jobs on IBM i using SQL table functions via ibmi-mcp-server. Use when user asks about: (1) finding jobs by status, user, subsystem, or type, (2) monitoring active job performance (CPU, I/O, memory), (3) detecting long-running SQL statements, (4) analyzing lock contention, (5) checking job queues, (6) replacing WRKACTJOB, WRKUSRJOB, WRKSBSJOB, WRKSBMJOB commands, or (7) any IBM i work management task." | `.claude/skills/work-management/SKILL.md` |
| attack-vector-scanning | > Reference for the 10 IBM i security attack vectors with scanning tools and remediation. Load when: (1) scanning for specific vulnerabilities by vector ID, (2) verifying assessment coverage across all 10 vectors, (3) looking up remediation commands for a finding. | `.agents/skills/attack-vector-scanning/SKILL.md` |
| attack-vectors | > Procedures for investigating IBM i privilege escalation attacks. Load when: (1) investigating trigger attacks, rename attacks, or adopted authority exploitation, (2) correlating authority exposure with exploitable attack paths, (3) assessing compound attack chains that escalate individual findings. | `.agents/skills/attack-vectors/SKILL.md` |
| audit-journal-analysis | > Reference for analyzing the IBM i audit journal (QAUDJRN) via SYSTOOLS table functions. Load when: (1) investigating security events or unauthorized activity, (2) analyzing authority failures or password events, (3) tracking profile swaps or system value changes, (4) running an incident investigation. | `.agents/skills/audit-journal-analysis/SKILL.md` |
| authority-exposure | > Investigation procedures for IBM i authority exposure. Load when: (1) checking what's exposed to *PUBLIC, (2) investigating library list security or search path vulnerabilities, (3) assessing impersonation risk on user profiles, (4) analyzing limited capabilities effectiveness. | `.agents/skills/authority-exposure/SKILL.md` |
| communication | "IBM i communication management, message queue monitoring, SMTP configuration, network status, TCP/IP connections, SNA device management, and system messaging using SQL services via ibmi-mcp-server" | `.agents/skills/communication/SKILL.md` |
| compliance-mapping | > Map IBM i security findings to compliance framework controls. Load when: (1) producing compliance reports, (2) mapping findings to CIS, NIST, or PCI DSS controls, (3) verifying assessment coverage against a regulatory framework. | `.agents/skills/compliance-mapping/SKILL.md` |
| database | "Db2 for i database management, SQL query generation, schema discovery, index analysis, database performance monitoring, application SQL analysis, and database utility operations via ibmi-mcp-server. Use when user asks about: (1) discovering schemas, tables, or columns, (2) writing SQL queries for Db2 for i, (3) analyzing database performance or plan cache, (4) inspecting MTIs or index advice, (5) diagnosing SQL errors or SQLCODE lookup, (6) comparing files or checking catalog health, (7) replacing DSPFD, DSPFFD, DSPDBR, PRTSQLINF commands, or (8) any IBM i database task." | `.agents/skills/database/SKILL.md` |
| db-optimization | > Database performance analysis and index optimization procedure. Load when the user asks about query performance, slow queries, index strategy, MTI analysis, database monitors, or query supervisor configuration. | `.agents/skills/db-optimization/SKILL.md` |
| ha-dr | "IBM i high availability and disaster recovery, journal management, save/restore operations, BRMS backup analysis, system mirroring, data migration, and replication monitoring using SQL services via ibmi-mcp-server" | `.agents/skills/ha-dr/SKILL.md` |
| health-check | > System health assessment procedure. Load when the user asks about system health, performance overview, CPU usage, memory pressure, "how is the system doing?", or wants a morning health check. | `.agents/skills/health-check/SKILL.md` |
| ibmi-security-fundamentals | > IBM i security domain knowledge: security levels, special authorities, *PUBLIC authority types, and core concepts. Load when: (1) reasoning about IBM i security mechanics, (2) interpreting authority settings or system values, (3) explaining IBM i security behavior to users. | `.agents/skills/ibmi-security-fundamentals/SKILL.md` |
| performance | "System performance monitoring, CPU and memory analysis, disk utilization, memory pool management, system health assessment, and resource tracking on IBM i using SQL services via ibmi-mcp-server" | `.agents/skills/performance/SKILL.md` |
| ptf-assessment | > PTF currency assessment and maintenance planning procedure. Load when the user asks about PTF status, outdated groups, critical updates, patch currency, or system maintenance planning. | `.agents/skills/ptf-assessment/SKILL.md` |
| schema-exploration | > Procedure for exploring unfamiliar database schemas on IBM i. Load when the user asks to explore a library or schema, wants to know what tables exist, needs to understand a table's structure, or wants to preview data. | `.agents/skills/schema-exploration/SKILL.md` |
| security | "Security assessment, vulnerability scanning, user profile analysis, authority management, library list security analysis, and remediation on IBM i using SQL services via ibmi-mcp-server. Use when user asks about: (1) finding users with excessive privileges, (2) identifying *PUBLIC authority exposures, (3) detecting attack vectors (trigger, rename, library list), (4) reviewing adopted authority risks, (5) analyzing library list security, (6) auditing command authorities, (7) generating remediation commands, or (8) any IBM i security assessment task." | `.agents/skills/security/SKILL.md` |
| security-sql-services | > Catalog of QSYS2 SQL services and views for security investigation. Use when you need to run ad-hoc SQL queries beyond what the MCP tools provide — find the right view or table function for user profiles, object privileges, system values, network connections, exit programs, and more. | `.agents/skills/security-sql-services/SKILL.md` |
| severity-classification | > Classify IBM i security findings by severity with context-aware checks. Load when: (1) rating severity of a finding, (2) deciding whether to upgrade or downgrade based on context, (3) detecting attack chains that escalate risk, (4) formatting a finding for output. | `.agents/skills/severity-classification/SKILL.md` |
| sql-error-diagnosis | > Procedure for decoding and resolving SQL errors on IBM i. Load when the user reports an SQLSTATE, SQLCODE, SQL error message, or query failure -- including syntax errors, object-not-found errors, data conversion errors, and authorization failures. | `.agents/skills/sql-error-diagnosis/SKILL.md` |
| sql-service-discovery | > Procedure for finding the right IBM i SQL Service for a user's question. Load when the user asks "what SQL Service does X?", "how do I query Y on IBM i?", "is there a QSYS2 view for Z?", or needs to discover available SQL Services by category or name. | `.agents/skills/sql-service-discovery/SKILL.md` |
| storage | "IBM i storage management, ASP utilization, IFS file operations, object management, library analysis, spool file management, and disk space monitoring using SQL services via ibmi-mcp-server. Use when user asks about: (1) ASP capacity, disk usage, or storage health, (2) browsing or searching the IFS, (3) listing objects in libraries or checking authorities/locks, (4) viewing spool files, output queues, or printer configurations, (5) analyzing storage consumers by user or job, (6) replacing WRKDSKSTS, WRKLNK, WRKOBJOWN, WRKSPLF, WRKOUTQ commands, or (7) any IBM i storage, IFS, object, or spool management task." | `.agents/skills/storage/SKILL.md` |
| system-audit | > System security baseline assessment and code-level vulnerability detection. Load when: (1) checking system configuration (QSECURITY, QAUDCTL, password policy), (2) investigating SQL injection vulnerabilities, (3) reviewing wrapped/obfuscated SQL PL code. | `.agents/skills/system-audit/SKILL.md` |
| system-config | "IBM i system configuration, system values management, subsystem configuration, PTF analysis, software inventory, TCP/IP setup, and system administration using SQL services via ibmi-mcp-server" | `.agents/skills/system-config/SKILL.md` |
| troubleshooting | > Iterative troubleshooting procedure for IBM i problems. Load when the user reports something is wrong, slow, hung, locked, or failing -- including object lock conflicts, hung jobs, high CPU, job errors, or unexpected system behavior. | `.agents/skills/troubleshooting/SKILL.md` |
<!-- GSD:skills-end -->

<!-- GSD:workflow-start source:GSD defaults -->
## GSD Workflow Enforcement

Before using Edit, Write, or other file-changing tools, start work through a GSD command so planning artifacts and execution context stay in sync.

Use these entry points:
- `/gsd-quick` for small fixes, doc updates, and ad-hoc tasks
- `/gsd-debug` for investigation and bug fixing
- `/gsd-execute-phase` for planned phase work

Do not make direct repo edits outside a GSD workflow unless the user explicitly asks to bypass it.
<!-- GSD:workflow-end -->

<!-- GSD:profile-start -->
## Developer Profile

> Profile not yet configured. Run `/gsd-profile-user` to generate your developer profile.
> This section is managed by `generate-claude-profile` -- do not edit manually.
<!-- GSD:profile-end -->
