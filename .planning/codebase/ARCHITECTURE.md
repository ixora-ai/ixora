# Architecture

**Analysis Date:** 2026-04-11

## Pattern Overview

**Overall:** Multi-Agent Orchestration Platform with Layered Authentication and Dynamic MCP Integration

**Key Characteristics:**
- **Agent-Centric Design**: Agno framework agents are the primary computational units
- **Component Registry**: YAML-based deployment with dependency resolution for agents, teams, workflows, and knowledge
- **Per-Request Auth**: Multi-user authentication with per-request MCP token resolution via context variables
- **Lazy Tool Connection**: MCP tools defer connection until auth credentials are available
- **FastAPI Gateway**: REST API entry point with middleware-based auth and session management
- **PostgreSQL Storage**: Persistent storage for sessions, runs, learning, and agentic memory

## Layers

**API Gateway Layer:**
- Purpose: REST endpoint for agent execution, session management, and knowledge operations
- Location: `app/main.py`, `app/gateway.py`
- Contains: FastAPI app setup, middleware stack, auth handler integration, route registration
- Depends on: Auth middleware, agent/team/workflow registry, PostgreSQL
- Used by: Frontend (carbon-ui), external clients

**Authentication & Authorization Layer:**
- Purpose: API key validation, per-user MCP connection resolution, rate limiting
- Location: `auth/middleware.py`, `auth/service.py`, `auth/connections.py`, `auth/mcp_tokens.py`
- Contains: APIKeyAuthMiddleware, AuthService, ConnectionsService, MCPTokenManager
- Depends on: PostgreSQL (API keys, user connections), RSA+AES encryption
- Used by: Gateway, MCP tool initialization

**Deployment & Registry Layer:**
- Purpose: YAML config parsing, component loading, dependency graph resolution
- Location: `app/registry.py`, `app/deployment.py`, `app/factory.py`
- Contains: Component registry (agents, teams, workflows, knowledge), dependency resolver, dynamic import loader
- Depends on: Agent/team/workflow modules, knowledge base modules
- Used by: AgentOS initialization at startup

**Agent Execution Layer:**
- Purpose: Individual agent instances with tools, skills, models, and learning
- Location: `agents/` directory
- Contains: Agent definitions (security_assistant, db_explorer, text2sql, etc.), shared defaults, tool builders
- Depends on: Agno framework, MCP tools, skills, PostgreSQL for storage
- Used by: Teams, workflows, direct agent runs

**Team & Workflow Layer:**
- Purpose: Multi-agent coordination and orchestration
- Location: `teams/`, `workflows/`
- Contains: Team definitions (ibmi_team), workflow definitions (security_assessment_v2)
- Depends on: Agents, models, instructions, MCP tools
- Used by: API routes for team/workflow execution

**Tool Provisioning Layer:**
- Purpose: MCP tool acquisition with auth-aware connection
- Location: `agents/utils/toolsets.py`, `agents/utils/lazy_mcp.py`
- Contains: Toolset builders (mcp_tools, exa_tools, slack_tools), LazyMCPTools for deferred connection
- Depends on: MCP server, per-request auth tokens
- Used by: Agent/team/workflow instantiation

**Knowledge & Learning Layer:**
- Purpose: Persistent learning, skill loading, documentation indexing
- Location: `learnings/`, `knowledge/`, `tools/rag/`
- Contains: Agent learning stores, skill definitions, RAG indexing, knowledge content management
- Depends on: PostgreSQL, OpenSearch/vector storage, embeddings
- Used by: Agents for context enhancement, skill retrieval

**Database Layer:**
- Purpose: PostgreSQL connection management, session/run persistence
- Location: `db/`
- Contains: Engine, session factory, connection URL resolution
- Depends on: PostgreSQL instance
- Used by: All persistent storage operations

**Frontend Layer:**
- Purpose: User interface for chat, session management, knowledge browsing
- Location: `carbon-ui/`
- Contains: Next.js 16 app, React components, API client, state management (Zustand)
- Depends on: Gateway API, IBM Carbon design system
- Used by: End users

## Data Flow

**Request → Response Flow:**

1. Frontend sends chat message with agent/team ID and API key
2. Gateway receives request, APIKeyAuthMiddleware validates key and resolves user connection
3. Auth middleware sets `mcp_connection_id` and `mcp_auth_token` context variables
4. Agent run starts; tools connect lazily to MCP server with per-user token
5. Agent executes, calls tools, updates learning/memory in PostgreSQL
6. Response streamed back to frontend via SSE or polling
7. Session and run records persisted

**MCP Tool Connection (Multi-User Auth):**

1. At startup: LazyMCPTools registers tool name-only stubs
2. During agent run: header_provider reads `mcp_auth_token` contextvar
3. Real MCP connection made with auth headers
4. Tool schemas resolved and stubs replaced with real implementations
5. LLM can now call tools with full schema validation

**Deployment Resolution:**

1. App startup loads YAML config from `IAASSIST_DEPLOYMENT_CONFIG`
2. `resolve_deployment_plan()` parses component keys (agents, teams, workflows, knowledge)
3. Dependency graph walked; transitive dependencies added to selection
4. Components dynamically imported via `_load_component()` using registry metadata
5. AgentOS instantiated with loaded components

## Key Abstractions

**Agent Instance:**
- Purpose: Represents a single deployable AI agent with specific domain, tools, and instructions
- Examples: `agents/db_explorer.py`, `agents/security_assistant.py`, `agents/text2sql.py`
- Pattern: Module-level Agent instance exported with `AGENT_ID` constant; deep_copy variant for team membership

**Team Instance:**
- Purpose: Coordinates multiple agents in a specific mode (coordinate, hierarchical, round-robin)
- Examples: `teams/ibmi_team.py`
- Pattern: Team wraps agent members via deep_copy to avoid tool/ID conflicts; leader model differs from member model

**Workflow:**
- Purpose: Multi-step orchestration with conditional branching and agent specialization
- Examples: `workflows/security_assessment.py`
- Pattern: Agno Workflow with Steps and Conditions; each step runs an agent with context from previous steps

**MCP Tools:**
- Purpose: IBM i system capabilities exposed as OpenAI-compatible tool schemas
- Examples: `db_utility`, `security_all`, `service_discovery` toolsets
- Pattern: MCPTools wrapper around HTTP or SSE connection; LazyMCPTools defers connection until auth available

**Instructions:**
- Purpose: Composable directive blocks for agent behavior, guardrails, and domain rules
- Examples: `agents/utils/common.py` (GUARDRAILS, DOMAIN_RULES, SQL_POLICY), `agents/instructions/{agent_id}.md`
- Pattern: Markdown strings or .md files concatenated in agent definitions

**Learning:**
- Purpose: Persistent memory of successful/failed patterns to improve future runs
- Examples: `learnings/global_search_store.py`, `learnings/namespaces.py`
- Pattern: Per-agent or team learning store; agents call `learning.add()` to record insights

## Entry Points

**API (FastAPI):**
- Location: `app/main.py`
- Triggers: HTTP requests to `/agents/{agent_id}/runs`, `/teams/{team_id}/runs`, etc.
- Responsibilities: Route dispatch, session management, streaming responses

**CLI (Agents):**
- Location: `agents/*.py` (if __name__ == "__main__")
- Triggers: `python -m agents.db_explorer`
- Responsibilities: Direct agent testing without API layer

**CLI (Auth Management):**
- Location: `auth/cli.py`, `auth/connections_cli.py`, `scripts/setup_multi_auth.py`
- Triggers: `apikeys`, `connections`, `uv run setup-auth`
- Responsibilities: API key provisioning, connection registration

**CLI (Learning Management):**
- Location: `learnings/cli.py`
- Triggers: `learnings` command
- Responsibilities: Learning store inspection and management

## Error Handling

**Strategy:** Layered exception handling with transparent error reporting

**Patterns:**
- Auth errors → 401 Unauthorized (APIKeyAuthMiddleware catches invalid keys)
- Deployment config errors → RuntimeError with detailed message (factory.create_agent_os)
- Tool execution errors → Tool returns error dict; agent interprets and reports to user
- MCP connection errors → LazyMCPTools stub triggers lazy connection on first call
- SQL errors → agents/utils/common.py ERROR_HANDLING guidelines; agent suggests fixes

## Cross-Cutting Concerns

**Logging:** Project-wide configured in `app/factory.py:configure_logging()`
- LOG_LEVEL env var controls Agno, team/workflow, and uvicorn log levels
- Per-module loggers use standard Python logging

**Validation:** Happens at multiple levels
- Auth middleware validates API key format and hashes against database
- Deployment registry validates all component keys and dependencies before loading
- Agents validate SQL queries before execution (via validate_query tool)
- Tasks requiring confirmation tools explicitly require user approval

**Authentication:** Middleware-based with context variable propagation
- APIKeyAuthMiddleware.dispatch validates Bearer token
- On success, sets request.state.auth_key and context variables (mcp_auth_token, mcp_connection_id)
- Context variables passed to tool header_provider for per-request auth

**Multi-System Support:** System naming and ID tagging
- SYSTEM_ID and SYSTEM_NAME env vars set in container startup
- Agents append system ID/name to their IDs and display names via `system_agent_id()` and `system_agent_name()`
- Allows multiple parallel deployments without collision

---

*Architecture analysis: 2026-04-11*
