# App, OS, Middleware — Agno Patterns

## Public surface

`os/__init__.py` exports `AgentOS` as the primary entry point. `os/app.py` defines the `AgentOS` class which composes routers, databases, knowledge bases, and middleware in `get_app()`. Settings live in `os/settings.py` (`AgnoAPISettings`); domain-specific config in `os/config.py` (`AgentOSConfig`, `SessionConfig`, `KnowledgeConfig`, …).

## Dominant shapes

**`AgentOS` class** (`os/app.py:192–342`): plain Python class with a large `__init__` accepting agents, teams, workflows, knowledge, databases, auth config, scheduler settings. **Composition over inheritance** — no dataclass decorator. Stores component lists, injects database/tracing configs. Property accessors (`_agents`, `_teams`, `_workflows`) filter to local instances (excluding RemoteAgent/RemoteTeam).

**Routers** (`os/routers/`): one module per domain (`agents/`, `session/`, `memory/`, `knowledge/`, `evals/`, `metrics/`, `traces/`, `approvals/`, `schedules/`, `registry/`, `components/`, `workflows/`, `teams/`). Each domain's `__init__.py` re-exports a single getter (e.g., `get_agent_router`). Getters take the AgentOS's `dbs` dict + settings, return an `APIRouter` with `Depends(get_authentication_dependency(settings))` injected globally.

**Config**: Pydantic `BaseModel` hierarchy. `AgentOSConfig` at the root with nested domain configs (`SessionConfig`, `MemoryConfig`, `KnowledgeConfig`, …), each containing `dbs: List[DatabaseConfig]`. `AgnoAPISettings` (Pydantic `BaseSettings`) loads from environment; CORS includes Agno SaaS origins by default.

**Auth**: `os/auth.py` defines `get_authentication_dependency()` returning a FastAPI dependency. `os/middleware/jwt.py` provides `JWTMiddleware` and `JWTValidator`. Security key overridable via `os_security_key` env var; JWT scopes map to resource access (e.g., `agents:read`, `schedules:write`).

## Naming conventions

- Router files: domain noun (`agents.py`, `session.py`, `knowledge.py`, `memory.py`, `metrics.py`, `evals.py`, …)
- Router getters: `get_<domain>_router(...)` → `APIRouter`
- Endpoint functions: REST verb + noun (`get_agent`, `list_sessions`, `create_session`, `update_agent`)
- Middleware classes: `*Middleware` suffix (`JWTMiddleware`, `TrailingSlashMiddleware`)
- Config classes: `*Config` suffix (`AgentOSConfig`, `SessionConfig`, `DatabaseConfig`)
- Settings: `*Settings` (`AgnoAPISettings`)

## Golden code excerpts

### 1. AgentOS `__init__` composition

`/libs/agno/agno/os/app.py:192–342`

```python
class AgentOS:
    def __init__(
        self,
        id: Optional[str] = None,
        db: Optional[Union[BaseDb, AsyncBaseDb]] = None,
        agents: Optional[List[Union[Agent, RemoteAgent, AgentFactory]]] = None,
        teams: Optional[List[Union[Team, RemoteTeam, TeamFactory]]] = None,
        workflows: Optional[List[Union[Workflow, RemoteWorkflow, WorkflowFactory]]] = None,
        knowledge: Optional[List[Knowledge]] = None,
        authorization: bool = False,
        authorization_config: Optional[AuthorizationConfig] = None,
        config: Optional[Union[str, AgentOSConfig]] = None,
        settings: Optional[AgnoAPISettings] = None,
        registry: Optional[Registry] = None,
        scheduler: bool = False,
    ):
        self.agents = agents
        self.teams = teams
        self.workflows = workflows
        self.knowledge = knowledge
        self.db = db
        self.settings = settings or AgnoAPISettings()
        self.registry = registry
        self.authorization = authorization

        self._initialize_agents()
        self._initialize_teams()
        self._initialize_workflows()
        self._populate_registry()
```

Composes everything as plain attributes; per-component initialization is delegated to private `_initialize_*` methods.

### 2. Router structure

`/libs/agno/agno/os/routers/session/session.py:39–50`

```python
def get_session_router(
    dbs: dict[str, list[Union[BaseDb, AsyncBaseDb, RemoteDb]]],
    settings: AgnoAPISettings = AgnoAPISettings(),
) -> APIRouter:
    """Create session router with comprehensive OpenAPI documentation."""
    session_router = APIRouter(
        dependencies=[Depends(get_authentication_dependency(settings))],
        tags=["Sessions"],
        responses={
            400: {"description": "Bad Request", "model": BadRequestResponse},
            401: {"description": "Unauthorized", "model": UnauthenticatedResponse},
        },
    )
    # Endpoints attached to session_router via @session_router.get/.post
    return session_router
```

Router getter receives shared `dbs` and `settings`, applies auth at router level (not per endpoint).

### 3. Settings + nested config

`/libs/agno/agno/os/settings.py:9–46` and `/libs/agno/agno/os/config.py:135–145`

```python
class AgnoAPISettings(BaseSettings):
    env: str = "dev"
    docs_enabled: bool = True
    os_security_key: Optional[str] = Field(default=None)
    authorization_enabled: bool = False
    cors_origin_list: Optional[List[str]] = Field(default=None, validate_default=True)

    @field_validator("cors_origin_list", mode="before")
    def set_cors_origin_list(cls, cors_origin_list):
        valid_cors = cors_origin_list or []
        valid_cors.extend(["http://localhost:3000", "https://app.agno.com"])
        return valid_cors

class AgentOSConfig(BaseModel):
    available_models: Optional[List[str]] = None
    chat: Optional[ChatConfig] = None
    evals: Optional[EvalsConfig] = None
    knowledge: Optional[KnowledgeConfig] = None
```

`BaseSettings` for env-driven config; `BaseModel` for nested domain config.

## What Ixora can borrow

- **Auth at router level**: `Depends(get_authentication_dependency())` applied to the whole router beats per-endpoint decorators. If Ixora's `auth_router` and `connections_router` apply auth manually per endpoint, hoist it to the router constructor.
- **Lifespan composition with `partial()`**: Agno combines lifespans (user + MCP + database + scheduler + httpx cleanup) via `_combine_app_lifespans()` using `partial()`. Ixora's `app/main.py` and `app/factory.py` may have inline lifespan logic — extract to a helper if it grows.
- **Pydantic for domain-nested config**: Ixora's deployment config (`app/config/deployments/*.yaml`) loads into Python via `app/deployment.py`. Defining nested Pydantic models for the YAML shape (rather than dicts) gives free validation + IDE autocomplete.
- **Composition over inheritance for the AgentOS factory**: Ixora's `app/factory.py:create_agent_os()` is already in this style — keep it. Don't subclass `AgentOS`.

## What NOT to borrow

- **Full router-per-domain at Ixora's scale**: Agno has ~12 routers. Ixora's auth/connection endpoints can stay merged. Splitting for the sake of mirroring Agno would dilute focus.
- **Agno's JWT/security model**: Agno's auth is bearer + optional JWT. Ixora's API key + multi-user connection routing is more complex — the auth middleware decrypts the caller's `system_connections` row into contextvars rather than exchanging a token — so keep the custom middleware.
- **A second MCP layer for IBM i execution**: Ixora already mounts AgentOS's own MCP server via `MCPServerConfig` in `app/factory.py`; IBM i execution itself is in-process over Mapepire with no MCP hop. Don't reintroduce an MCP hop between the API and the IBM i.
- **Remote*Factory / Registry at full scale**: useful only if Ixora later supports remote agents. Premature otherwise.
