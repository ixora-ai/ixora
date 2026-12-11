# How agno 3.3 lays out its code

Paths are relative to the installed package (`$AGNO` in SKILL.md). Checked against agno 3.3.3; re-check a path with `rg` before relying on it after an upgrade.

| Subsystem | Where | Shape |
|---|---|---|
| Agent | `agent/agent.py` | `@dataclass(init=False) class Agent`: a large field list and a hand-written `__init__`. Behaviour lives in private modules beside it: `_init.py`, `_run.py`, `_tools.py`, `_messages.py`, `_managers.py`, `_session.py`, `_storage.py` (includes `from_dict`), `_hooks.py`, `_response.py`. `factory.py` has `AgentFactory`, `remote.py` has `RemoteAgent`, `protocol.py` has `AgentProtocol`. |
| Team | `team/team.py` | Same shape as `Agent`, plus `mode.py` (`TeamMode`), `task.py` and `_task_tools.py`. |
| Models | `models/base.py`, `models/<provider>/` | `@dataclass class Model(ABC)` holds identity, capability flags and retry settings; one directory per provider. `models/utils.py:get_model` accepts a `Model` or a `"provider:id"` string. |
| Tools | `tools/decorator.py`, `tools/function.py`, `tools/toolkit.py` | `@tool` wraps a callable into a `Function` (Pydantic, because it crosses the model boundary); `Toolkit` is a plain class that registers methods as functions. |
| Databases | `db/base.py`, `db/<provider>/`, `db/migrations/manager.py`, `db/schemas/` | `BaseDb(ABC)` with configurable table names; `agno/db/__init__.py` imports providers lazily through a module `__getattr__`; `MigrationManager` upgrades table versions. |
| Knowledge | `knowledge/knowledge.py`, `knowledge/protocol.py` | `@dataclass(init=False) class Knowledge`; `KnowledgeProtocol` is a `runtime_checkable` Protocol, so any class with its methods can stand in. |
| Vector stores | `vectordb/base.py`, `vectordb/pgvector/` | `VectorDb(ABC)`, one directory per provider. |
| Memory and learning | `memory/manager.py`, `learn/machine.py`, `learn/stores/` | `MemoryManager` and `LearningMachine` are dataclasses; each learning store (user profile, user memory, learned knowledge, decision log, ...) is its own module. |
| AgentOS | `os/app.py`, `os/routers/<domain>/`, `os/config.py`, `os/settings.py` | `AgentOS` is a plain class that composes routers and lifespans. Each domain exposes `get_<domain>_router(...)` returning an `APIRouter`. `Authorization` is the one object for verification keys, roles and audit (the old `AuthorizationConfig` is deprecated); `MCPConfig` and `AgentOSConfig` are Pydantic; `AgnoAPISettings` is a `BaseSettings`. |
| Auth | `os/middleware/jwt.py`, `os/scopes.py`, `os/auth.py` | `AuthMiddleware` verifies JWTs and service-account tokens and checks route scopes; `middleware/user_scope.py:get_scoped_user_id` reads the isolated user. |
| Roles and audit | `os/authz/authorization.py`, `os/authz/_role_store.py`, `os/authz/audit.py`, `os/authz/admin_router.py` | `Authorization(db=, trust_token_scopes=, audit=)` plus `define_role(...)` builds the role store, the `/authz` routes and the audit sink; `DbAuditSink` (in `audit.py`) persists the change trail and the decision trail, and `GET /authz/audit` and `/authz/decisions` read them. |
| MCP server | `os/mcp.py` | Built-in run and session tools (`MCPConfig(default_tools=True)`); custom tools come from `MCPConfig(tools=...)`; the server name and instructions are `MCPConfig` fields. `run/utils.py:public_run_payload` is the run payload clients see, without a tool call's server-only `resume_state`. |
| MCP client | `tools/mcp/`, `tools/mcp/pause.py` | `MCPTools` connects to an MCP server; `pause.py` pauses a run for an elicitation when `pause_on_elicitation` is on. |
| Interfaces | `os/interfaces/slack/`, `os/interfaces/msteams/` | One package per chat app; each builds a `BaseInterface` with its own routes. |
| Registry | `registry/registry.py`, `registry/_reserved.py` | `@dataclass class Registry` of tools, models, dbs, vector dbs, knowledge and learning, used to rehydrate stored components. `_reserved.py` holds the ids of agno's built-in components (`MANAGER_RESOURCES`). |
| Company OS | `company/manager.py`, `company/files.py`, `db/sql/company.py`, `os/routers/company/`, `tools/company.py` | `CompanyManager` holds most writes to Goals, Sources, Projects and Tasks; the routers and `CompanyTools` call it. Files (`company/files.py`), Routine schedules, setup Sources and archive cascades (`db/sql/company.py`, and `db/sql/goal_routines.py` for a Goal's Routines) are written outside it. Routines are schedules (`os/routers/company/heartbeat.py`); the built-in Routine skills and templates are in `company/skills/`. Task runs start in `os/routers/company/runs.py`. Started by `AgentOS(company=...)`. |
| OS Manager | `os/manager/config.py`, `os/manager/manager.py`, `os/manager/schedule_control.py`, `os/manager/background_runs.py` | `OSManager` (in `config.py`) is the options object passed as `AgentOS(manager=...)`; `manager.py` builds the built-in manager team (`superagent`, Ixora Assistant) and its tools from it. |
| Workflows | `workflow/workflow.py`, `workflow/step.py`, `workflow/condition.py` | `Workflow`, `Step`, `Condition` (and `Loop`, `Parallel`, `Router`) are dataclasses that compose into a steps list. |
| Runs | `run/base.py`, `run/agent.py` | `RunContext` is a dataclass; `RunStatus` is a `str` Enum; events are `*Event` classes. |
| Skills | `skills/agent_skills.py`, `skills/loaders/` | `Skills` aggregates loaders such as `LocalSkills`. |
| Scheduler | `scheduler/manager.py`, `poller.py`, `executor.py` | Started by `AgentOS(scheduler=True)`; runs call the OS's own HTTP API. |

## Naming

- An `a` prefix marks the async twin: `run` / `arun`, `response` / `aresponse`. Agents and teams stream through `run(stream=True)`; models have `response_stream`.
- `<Thing>Factory`, `Remote<Thing>`, `<Thing>Config`, `<Thing>Settings`, `*Middleware`, `*Event`, `*Status`.
- Providers carry the provider name: `PostgresDb`, `PgVector`, `Claude`, `OpenAIChat`.
