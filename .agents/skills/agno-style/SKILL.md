---
name: agno-style
description: Write Ixora platform code the agno way. Find the agno 3.3 API that already covers a need before writing code, extend Ixora's existing wiring instead of adding a parallel path, patch agno narrowly where it falls short, and skip agno patterns that are overkill at Ixora's scale. Use when adding or changing code under app/, auth/, runtime/, registry/, db/, knowledge/, learning/, skills/, vault/, connections/ or agents/utils/; when wiring an agent, team, workflow, route, middleware, model, toolkit, database or knowledge base into AgentOS; when reviewing such a change; when asking "does agno already do this?"; or when upgrading agno.
metadata:
  internal: true
---

# agno-style

Ixora is built on agno, pinned in `pyproject.toml` (3.3.x). Most platform needs already have an agno answer, and Ixora's own code is mostly wiring around it plus a few narrow patches. Look for that answer first, then fit the new code to the wiring that exists.

## Find the agno answer first

Read the installed package: it is the pinned version. Docs, memory and a newer agno checkout drift from it.

```bash
AGNO=$(uv run python -c "import agno, pathlib; print(pathlib.Path(agno.__file__).parent)")
uv run python -c "import importlib.metadata as m; print(m.version('agno'))"
rg --no-ignore -n "class Authorization\b|def get_model\b" "$AGNO"
```

`rg` skips the package without `--no-ignore`: uv writes a `.gitignore` of `*` into `.venv`.

Then find where Ixora already wires that part of agno, and extend it:

| Concern | agno API | Ixora wiring |
|---|---|---|
| App assembly | `AgentOS` (`base_app`, `lifespan`, `registry`, `mcp=MCPConfig`, `scheduler`, `tracing`) | `app/factory.py:create_agent_os`, entry point `app/main.py` |
| Auth | `Authorization` (verification keys, audience, admin scope, `db`, managed roles via `define_role`, `audit=`), `AgentOS(user_isolation=)`, `AuthMiddleware` (JWT, scopes), service accounts | `app/factory.py:authorization`, `auth/roles.py` (role store), `auth/audit.py` (audit sink), `auth/caller.py`, `auth/decisions.py`, `auth/scopes.py`, `auth/issuer.py` |
| Databases | `PostgresDb`, `MigrationManager` | `db/session.py:get_postgres_db`, `db/migrate.py` |
| Knowledge | `Knowledge`, `PgVector` | `knowledge/factory.py:create_knowledge` |
| Learning | `LearningMachine` (`agno.learn`) | `learning/factory.py:get_learning` |
| Models | `agno.models.utils.get_model("provider:id")` | `agents/base.py:get_model`, `runtime/models.py`, `registry/models.py` |
| Tools | `Toolkit`, `Function`, `@tool` | `agents/tools/ibmi/toolkit.py:IBMiToolkit`, `agents/utils/toolsets.py` |
| DB-backed components | `Registry` | `registry/__init__.py:create_registry` |
| Skills | `Skills`, `LocalSkills` (`agno.skills`) | `skills/`, agent modules under `agents/` |
| Workflows | `Workflow`, `Step`, `Condition` | none in Ixora; see agno's cookbook, `cookbook/04_workflows/` in agno-agi/agno |

Read [references/agno-layout.md](references/agno-layout.md) when you need to mirror how agno itself shapes a class, splits a module or names things, or to find where a subsystem lives in the package.

## Shapes to follow

- One construction path per object: a factory that returns a fully wired agno object (`create_knowledge`, `get_learning`, `get_postgres_db`, `create_registry`). Memoize process-wide instances, and build lazily when importing would need Postgres (`learning/knowledge.py` uses a module `__getattr__`) so unit tests import without infrastructure.
- `@dataclass` for internal records; Pydantic models at HTTP and YAML boundaries (the routers, `app/manifest/schema.py`); pydantic-settings only in `config/`.
- A router per domain module, exported as `<domain>_router` and included in `app/factory.py:ixora_base_app`.
- A private `_module.py` once a module holds several concerns (`learning/_storage.py`, `learning/_format.py`), not before.

## Patching agno

When agno falls short, wrap the one agno function involved in an `app/_*.py` module, import it from `app/_startup.py`, and state in its docstring what it fixes and when to remove it (`app/_agent_load.py`, `app/_anthropic_strict_tools.py`). Prefer that to copying agno code or re-implementing a feature. Check the installed agno first: the fix may have landed.

When upgrading agno, re-check each patch imported by `app/_startup.py` against its removal note, and every private agno symbol Ixora uses against the new version:

```bash
rg -U -n --type py 'from agno[\w.]* import (\([^)]*|[^\n(]*)\b_[a-z]|agno[\w.]*\._[a-z]' \
  app agents auth runtime registry skills connections vault knowledge learning db workflows
```

`-U` matters: `app/mcp_async/tools.py` imports five private `agno.os.mcp` helpers inside one parenthesized import. An import alias such as `as _agno_get_model` also matches; skip it.

## Not worth borrowing at this scale

- An ABC or Protocol before a second implementation exists.
- Provider registries or lazy `__getattr__` provider imports: Ixora runs one Postgres and one vector store.
- `AgentFactory`, `RemoteAgent` or remote teams without a concrete use.
- Rewriting working code to match an agno shape. Apply these shapes to code you are already changing.

## Gotchas

- On an exact method-and-path match, agno's route replaces the `base_app` route (`on_route_conflict` defaults to `preserve_agentos`, logged as a warning). To replace an agno route, splice into `app.router.routes` after `get_app()`, ahead of the root MCP `Mount` (`app/models_router.py:install_models_routes`). A route added with `include_router` after `get_app()` lands behind that Mount: it appears in `/openapi.json` and returns 404.
- Roles live in agno's role store (`auth/roles.py`). Write them only through ixora's routes and `PrincipalService`, which run the guards (last admin, role exists) and the service-account resync; agno's own `/authz` writes are refused in `auth/caller.py`.
- agno decides a service-account token on its stored scopes and never applies a managed role to it. `auth/service_accounts.py:resync` keeps the stored scopes equal to the role, so any change to a role's scopes, an owner's role or a mint goes through it.
- A token carries no scopes except an admin's `agent_os:admin` (`trust_token_scopes=True`). `auth/caller.py` copies a person's role scopes onto `request.state.scopes` so agno's schedule and approval gates see them.
- Every route needs a policy in `auth/scopes.py`. An unmapped route answers 403 `route_unmapped` to everyone but admins, and `tests/http/test_route_scopes.py` fails.
- agno gates only its built-in MCP tools. A custom tool passed through `MCPConfig(tools=...)` gets no scope or ownership check; apply the built-ins' gates yourself, as `app/mcp_async/tools.py` does.
- Build databases only through `db.get_postgres_db()`. agno's registry dedupes databases by `id` and warns about every distinct instance that shares one.
- The registry rehydrates a DB-backed agent's stored tools by toolkit name and function name, and its stored model by exact `(id, provider, name)`. A toolkit missing from `create_registry()` does not come back, and a model whose `name` or `provider` changes orphans every stored config (see `agents/base.py:_endpoint_model`).
- agno falls back to `os.environ` for credentials, and a value set only in `.env` is visible to pydantic-settings but not to agno. Pass typed settings to agno constructors explicitly (`agents/utils/toolsets.py:slack_tools`).
- `get_app()` rebuilds the CORS middleware and drops `*`. `app/cors.py:restore_wildcard_cors` puts it back and has to run after `get_app()`.
- Never add `agno-infra` as a dependency: its empty `agno/__init__.py` replaces agno's own and breaks imports.
- Keep `openinference-instrumentation-agno` at or above the floor in `pyproject.toml`; older versions cannot instrument agno 3.0, and tracing turns off without an error.
