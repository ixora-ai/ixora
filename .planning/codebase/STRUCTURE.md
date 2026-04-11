# Codebase Structure

**Analysis Date:** 2026-04-11

## Directory Layout

```
/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora/
├── app/                        # FastAPI app, deployment logic, registry
├── agents/                      # Individual agent definitions and tools
├── teams/                       # Multi-agent team orchestrations
├── workflows/                   # Workflow definitions with step orchestration
├── auth/                        # API key auth, multi-user MCP token management
├── db/                          # PostgreSQL engine and session factory
├── learnings/                   # Persistent learning stores and skill discovery
├── knowledge/                   # Knowledge base definitions and RAG indexing
├── tools/                       # External tool integrations (RAG client)
├── carbon-ui/                   # Next.js 16 frontend (React + TypeScript)
├── scripts/                     # Deployment, setup, and utility scripts
├── deploy/                      # Deployment templates and Railway config
├── docs/                        # Project documentation
├── tests/                       # Test suite
├── artifacts/                   # Generated indexes, embeddings, models (cache)
├── .planning/codebase/          # GSD codebase analysis documents
├── compose.yaml                 # Docker Compose dev environment
├── Dockerfile                   # Main app image
├── pyproject.toml              # Python project metadata, dependencies
└── agent_models.yaml           # Per-agent model overrides configuration
```

## Directory Purposes

**app/**
- Purpose: FastAPI application, deployment config loader, component registry
- Contains: Entry point (main.py), gateway, factory, deployment resolver, configuration YAML
- Key files: `main.py`, `factory.py`, `deployment.py`, `registry.py`, `config/app.yaml`

**agents/**
- Purpose: Individual AI agent definitions with domain-specific tools and instructions
- Contains: Agent classes (db_explorer.py, security_assistant.py, etc.), shared defaults, instruction blocks
- Key files: `base.py` (get_model, get_embedder, defaults), `config.py` (centralized env vars)
- Subdirectories: `tools/` (ibmi_cli.py, builder.py), `utils/` (toolsets, lazy MCP), `instructions/` (markdown blocks), `schemas/` (Pydantic models)

**teams/**
- Purpose: Multi-agent orchestration in coordinate/hierarchical modes
- Contains: Team definitions with member delegation and synthesis logic
- Key files: `ibmi_team.py` (8-agent coordinate team), `multi_system_security.py`

**workflows/**
- Purpose: Multi-step workflows with conditional branching and specialized agents
- Contains: Workflow definitions using Agno Step and Condition
- Key files: `security_assessment.py` (researcher → analyst → DA → rescan → synthesis)
- Subdirectories: `agents/` (workflow-specific inline agents and shared variants)

**auth/**
- Purpose: API key authentication, multi-user MCP connection resolution
- Contains: Middleware, services, token management, database models
- Key files: `middleware.py` (validates API keys, sets context vars), `mcp_tokens.py` (RSA+AES encryption), `connections.py` (manages IBM i connections), `service.py` (auth business logic)
- CLI: `cli.py` (apikeys command), `connections_cli.py` (connections command)

**db/**
- Purpose: PostgreSQL connection and session management
- Contains: Connection string resolution, SQLAlchemy engine and session factories
- Key files: `session.py` (get_postgres_db), `url.py` (connection URL builder), `engine.py` (engine factory)

**learnings/**
- Purpose: Persistent agent and team learning with namespace organization
- Contains: Learning store implementations, skill discovery, RAG knowledge bases
- Key files: `namespaces.py` (learning categories), `helpers.py` (loading), `knowledge.py` (team-level learning)
- CLI: `cli.py` (learnings command for inspection)

**knowledge/**
- Purpose: IBM i domain knowledge for agents
- Contains: Domain-specific knowledge bases, security model definitions, SQL Service metadata
- Subdirectories: `security/` (context, compliance rules), `sql/` (Service catalog), others
- Integration: RAG-indexed for retrieval by knowledge_agent

**tools/rag/**
- Purpose: RAG client and indexing utilities
- Contains: OpenSearch/vector store client, embedding helpers
- Key files: `rag_client.py`, `rag_tools.py`

**carbon-ui/**
- Purpose: Next.js 16 frontend for Ixora platform
- Contains: React components, API client, state management, styling
- Key files: `app/layout.tsx` (root layout), `app/(app)/page.tsx` (chat page), `src/store.ts` (Zustand store)
- API layer: `src/api/` (os.ts for AgentOS API, routes.ts for endpoints, knowledge.ts for knowledge ops)
- Components: `src/components/` (Chat, SessionManager, CodeBlock, etc.)
- Styling: `src/styles/`, `globals.css` (Carbon + custom SCSS)

**scripts/**
- Purpose: Setup, deployment, and CLI utilities
- Contains: Multi-auth setup wizard, deployment scripts, tool parsing
- Key files: `setup_multi_auth.py` (interactive auth setup), others for deployment/release

**deploy/**
- Purpose: Deployment templates and infrastructure configuration
- Contains: Docker Compose overrides, Railway templates, Helm configurations
- Key files: Service configurations for staging, production

**docs/**
- Purpose: Architecture, API, and operational documentation
- Contains: Reference guides, deployment guides, troubleshooting

**tests/**
- Purpose: Test suite for core functionality
- Contains: Unit tests, integration tests, fixtures

**artifacts/**
- Purpose: Generated/cached artifacts
- Contains: Embedding model caches, vector index snapshots, local model artifacts
- Generated: Yes | Committed: No

## Key File Locations

**Entry Points:**
- `app/main.py`: FastAPI application entry point; starts with `python -m app.main`
- `carbon-ui/src/app/layout.tsx`: Next.js root layout
- `carbon-ui/src/app/(app)/page.tsx`: Chat interface main page

**Configuration:**
- `app/config/app.yaml`: Chat quick prompts, agent descriptions
- `app/config/deployments/full.yaml`: Default component selection for agents, teams, workflows, knowledge
- `agents/config.py`: Centralized environment variable parsing (models, MCP URLs, API keys)
- `agent_models.yaml`: Per-agent model overrides (e.g., use Claude 3.5 Sonnet for specific agent)
- `.env`: Local development secrets (NOT committed; use example.env as template)
- `example.env`: Template showing required env vars
- `compose.yaml`: Docker Compose service definitions

**Core Logic:**
- `app/factory.py`: AgentOS initialization with deployment resolution
- `app/deployment.py`: YAML parsing, dependency resolution, component loading
- `app/registry.py`: Component registry metadata and loaders
- `agents/base.py`: Shared agent defaults, model resolution, embedder factory
- `agents/utils/toolsets.py`: Tool builder factories (mcp_tools, exa_tools, slack_tools)
- `agents/utils/lazy_mcp.py`: Lazy-connecting MCP tools for auth-deferred connections
- `auth/middleware.py`: API key validation and context variable setup
- `auth/mcp_tokens.py`: RSA+AES token encryption, MCP auth header provision

**Testing:**
- `tests/`: Pytest suite with fixtures and test modules

## Naming Conventions

**Files:**
- `agents/{domain_name}.py`: Agent definitions (db_explorer.py, security_assistant.py)
- `{entity}_team.py`: Team definitions (ibmi_team.py)
- `{workflow_name}_workflow.py` or `{workflow_name}.py`: Workflow definitions (security_assessment.py)
- `{name}_router.py`: FastAPI routers (connections_router.py, auth_router.py)
- `{name}_middleware.py`: Starlette middleware (APIKeyAuthMiddleware in middleware.py)
- `{name}_service.py`: Business logic services (AuthService, ConnectionsService)
- `agents/instructions/{agent_id}.md`: Agent instruction markdown files

**Directories:**
- `agents/`: Plural for collections of items
- `{component_name}/`: Snake_case for feature directories
- `(app)/`: Parentheses in Next.js routing (route groups)

**Functions/Classes:**
- Agents: UPPER_SNAKE_CASE for module-level constants (AGENT_ID, NAME, DESCRIPTION)
- Functions: lowercase_snake_case (def get_model, def resolve_deployment_plan)
- Classes: PascalCase (Agent, Team, MCPTools, LazyMCPTools)

**Variables:**
- lowercase_snake_case for local variables and parameters
- UPPER_SNAKE_CASE for module-level constants

## Where to Add New Code

**New Agent:**
1. Create `agents/{domain_name}.py`
2. Import shared defaults from `agents/base.py`
3. Define AGENT_ID constant (extracted by registry if `_extract_string_constant`)
4. Add to registry in `app/registry.py` (auto-added if using standard pattern)
5. Register in `agents/config.py` tool lists if it uses MCP tools
6. Add instruction file to `agents/instructions/{AGENT_ID}.md` (optional but recommended)
7. Write tests in `tests/agents/test_{domain_name}.py`

**New Team:**
1. Create `teams/{name}_team.py`
2. Import member agents and compose via `Team()` from Agno
3. Define TEAM_ID and compose instructions
4. Add to registry in `app/registry.py` under teams section
5. Test via `python -c "from teams.{name}_team import {name}_team; {name}_team.print_response('test')"`

**New Workflow:**
1. Create `workflows/{workflow_name}.py`
2. Define WORKFLOW_ID constant
3. Create Step instances for each workflow stage
4. Use inline agents for workflow-specific logic
5. Reference module-level agents for reusable domain expertise
6. Add to registry in `app/registry.py` under workflows section

**New Utility/Tool:**
1. **Shared across agents:** `agents/utils/{name}.py`
2. **Agent-specific:** `agents/tools/{name}.py`
3. **Frontend:** `carbon-ui/src/{components,hooks,lib}/{name}.{ts,tsx}`

**New API Route:**
1. Create new router in `app/routers/{name}_router.py` or extend existing
2. Import in `app/main.py` and add via `base_app.include_router()`
3. Use auth dependencies if protected: `from auth.dependencies import verify_api_key`

**New Database Model:**
1. Create model in `db/models/{entity}.py` or inline in existing models file
2. Update migrations or use SQLAlchemy ORM directly
3. Create `db/session.py` helper if new session pattern needed

**New Knowledge Base:**
1. Create `knowledge/{domain}/` directory structure
2. Add content files (markdown, JSON) or programmatic definitions
3. Register in deployment config `app/config/deployments/*.yaml` under knowledge section
4. Implement RAG indexing via `tools/rag/` if searchable

## Special Directories

**artifacts/:**
- Purpose: Generated caches and indexes
- Generated: Yes (by embedding models, RAG indexing)
- Committed: No (in .gitignore for size reasons)
- Notes: Safe to delete; will regenerate on first use

**.next/:**
- Purpose: Next.js build artifacts
- Generated: Yes (by `next build`)
- Committed: No
- Notes: Build cache; safe to delete

**.mypy_cache/ .ruff_cache/ __pycache__/:**
- Purpose: Linter and type-checker caches
- Generated: Yes
- Committed: No
- Notes: Safe to delete; regenerated on next run

**.planning/codebase/:**
- Purpose: GSD codebase analysis documents
- Generated: Yes (by `/gsd-map-codebase`)
- Committed: Yes
- Notes: Reference documents for implementation planning

**.env (development):**
- Purpose: Local environment overrides
- Committed: No (in .gitignore)
- Notes: Copy from `example.env`, fill in local values

---

*Structure analysis: 2026-04-11*
