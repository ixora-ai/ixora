"""Roles, scopes, and the scope each route requires.

The admin scope is agno's own ``agent_os:admin``: agno treats a caller holding
it as an admin, and so does ixora (``Principal.is_admin``). A member holds the
narrow bundle below, which covers agno's default service-account scopes.

Every route has exactly one policy, looked up in this order:

1. **public** (:data:`PUBLIC_PATHS` and agno's own public paths): no caller.
   agno's API description and OS metadata (:data:`DEV_PUBLIC_PATHS`) are
   public only with ``RUNTIME_ENV=dev``; elsewhere they are **any caller**;
2. **ixora** (:data:`IXORA_SCOPE_MAPPINGS`): ixora's caller middleware checks
   the scopes, since agno's ``AuthorizationConfig`` takes no extra mappings;
3. **agno** (agno's default map and the A2A interface's): agno's
   ``AuthMiddleware`` checked them;
4. **any caller** (:data:`ANY_CALLER`): authenticated, no scope;
5. **unmapped**: admins only (``403 route_unmapped`` for everyone else).

Map lookups follow agno's rules: an exact ``METHOD /path`` key first, then
fnmatch patterns in insertion order, where ``*`` also matches ``/``. Paths are
relative to the AgentOS mount (``/agents``, never ``/full/agents``).
"""

from __future__ import annotations

import fnmatch
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from agno.os.config import MCP_SERVER_CARD_PATH
from agno.os.interfaces.a2a.scopes import get_a2a_scope_mappings
from agno.os.scopes import (
    get_default_scope_mappings,
    get_required_scopes_for_route,
    get_resource_context_from_path,
    has_required_scopes,
    parse_scope,
)
from agno.os.service_accounts import get_privileged_scopes

from config import settings

if TYPE_CHECKING:
    from auth.principals import Role

ADMIN_SCOPE = "agent_os:admin"

ROLE_SCOPES: dict[Role, list[str]] = {
    "admin": [ADMIN_SCOPE],
    "member": [
        "config:read",
        "agents:read",
        "agents:run",
        # Archive: the handler allows only the agent's owner or an admin.
        "agents:delete",
        "teams:read",
        "teams:run",
        "workflows:read",
        "workflows:run",
        "sessions:read",
        "sessions:write",
        "sessions:delete",
        "memories:read",
        "memories:write",
        "memories:delete",
        "schedules:read",
        "schedules:write",
        "schedules:delete",
        "approvals:read",
        "approvals:write",
        "traces:read",
        "components:read",
        "components:write",
        "components:delete",
        # agno's user isolation keeps each of these to the caller's own rows;
        # shared (unowned) knowledge and learnings stay admin-only to change.
        "knowledge:read",
        "knowledge:write",
        "knowledge:delete",
        "learnings:read",
        "learnings:write",
        "learnings:delete",
        "evals:read",
        "evals:write",
        "evals:delete",
        "metrics:read",
        "service_accounts:read",
        "service_accounts:write",
        "service_accounts:delete",
        "connections:read",
        "connections:write",
        "connections:delete",
        "connections:run",
        "skills:read",
        "skills:write",
        "skills:delete",
        "toolkits:read",
        "toolkits:write",
        "toolkits:delete",
    ],
}

# Reached with no credential. Passed to agno as ``excluded_route_paths``; agno
# adds its own defaults (:data:`AGNO_PUBLIC_PATHS`).
PUBLIC_PATHS: tuple[str, ...] = (
    "/auth/login",
    "/auth/token",
    "/auth/logout",
    "/healthz",
    "/favicon.ico",
)

# What agno's AuthMiddleware lets through on its own: its default public
# routes, and the MCP server card ("discovery before authentication").
AGNO_PUBLIC_PATHS: tuple[str, ...] = (
    "/",
    "/health",
    "/info",
    "/docs",
    "/redoc",
    "/openapi.json",
    "/docs/oauth2-redirect",
    MCP_SERVER_CARD_PATH,
)

# agno's public paths that describe the API and the OS (every route, the
# version): public only with RUNTIME_ENV=dev. Elsewhere they need a
# credential, and app.factory.require_credential_for_dev_paths takes them out
# of agno's AuthMiddleware exclusions.
DEV_PUBLIC_PATHS: tuple[str, ...] = (
    "/info",
    "/docs",
    "/redoc",
    "/openapi.json",
    "/docs/oauth2-redirect",
)

_HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")

IXORA_SCOPE_MAPPINGS: dict[str, list[str]] = {
    # Stored IBM i connections. A ref may hold a '/' (owner/name).
    "GET /connections": ["connections:read"],
    "GET /connections:default": ["connections:read"],
    "PUT /connections:default": ["connections:write"],
    "DELETE /connections:default": ["connections:write"],
    "POST /connections": ["connections:write"],
    "POST /connections/probe": ["connections:write"],
    "POST /connections/*/check": ["connections:write"],
    # Read-only SQL as the caller's own connection.
    "POST /connections/*/explore": ["connections:run"],
    "GET /connections/*": ["connections:read"],
    "PATCH /connections/*": ["connections:write"],
    "DELETE /connections/*": ["connections:delete"],
    # Binding consents to others running on your connection.
    "PUT /agents/*/bindings": ["connections:write"],
    # The handlers allow only the agent's owner or an admin.
    "PUT /agents/*/model": ["components:write"],
    "POST /agents/*/versions/*/current": ["components:write"],
    "POST /manifests:apply": ["components:write"],
    "POST /manifests:diff": ["components:read"],
    "GET /manifests/schema": ["components:read"],
    "GET /toolsets": ["agents:read"],
    "GET /toolsets/*": ["agents:read"],
    "GET /skills": ["skills:read"],
    "GET /skills/*": ["skills:read"],
    "POST /skills": ["skills:write"],
    "DELETE /skills/*": ["skills:delete"],
    # External MCP servers. The handlers enforce ownership, and that only an
    # admin shares one or points it at a private address.
    "GET /toolkits": ["toolkits:read"],
    "POST /toolkits/*/test": ["toolkits:write"],
    "GET /toolkits/*": ["toolkits:read"],
    "POST /toolkits": ["toolkits:write"],
    "PATCH /toolkits/*": ["toolkits:write"],
    "DELETE /toolkits/*": ["toolkits:delete"],
    # Model providers are admin-only on purpose, reading their URLs included.
    "GET /model-providers": ["config:write"],
    "GET /model-providers/supported": ["config:write"],
    "POST /model-providers": ["config:write"],
    "POST /model-providers/*/check": ["config:write"],
    "PATCH /model-providers/*": ["config:write"],
    "DELETE /model-providers/*": ["config:write"],
    "POST /models": ["config:write"],
    # The platform default model: every member reads it, admins change it.
    "GET /models/default": ["config:read"],
    "PUT /models/default": ["config:write"],
    "DELETE /models/default": ["config:write"],
    "DELETE /models/*": ["config:write"],
    "GET /secrets": ["vault:read"],
    "GET /vault/status": ["vault:read"],
    "PUT /secrets/*": ["vault:write"],
    "POST /vault/rotate": ["vault:write"],
    "DELETE /secrets/*": ["vault:delete"],
    "GET /auth/users": ["users:read"],
    "POST /auth/users": ["users:write"],
    "PATCH /auth/users/*": ["users:write"],
    "POST /auth/users/*": ["users:write"],
    "DELETE /auth/users/*": ["users:delete"],
    # agno routes its default map leaves out. Resume and fork also check the
    # run scope inside agno's handlers.
    "POST /agents/*/runs/*/resume": ["agents:run"],
    "POST /agents/*/sessions/*/fork": ["agents:run"],
    "POST /teams/*/runs/*/resume": ["teams:run"],
    "POST /teams/*/sessions/*/fork": ["teams:run"],
    "POST /workflows/*/runs/*/resume": ["workflows:run"],
    "POST /knowledge/content/*/refresh": ["knowledge:write"],
    # agno's placeholder for the durable run queue ixora does not enable.
    **{
        f"{method} {path}": [ADMIN_SCOPE]
        for method in _HTTP_METHODS
        for path in ("/queue", "/queue/*")
    },
}

# Authenticated, no scope: who-am-I, the scope catalog, a person's own login
# link, and MCP. Each MCP tool checks the scopes of the REST route it stands
# for: agno's built-in tools themselves, ixora's async tools through the same
# agno helpers (app/mcp_async). A custom MCP tool without that gate is open to
# every authenticated caller.
ANY_CALLER: tuple[tuple[str, str], ...] = (
    ("GET", "/auth/me"),
    ("GET", "/auth/scopes"),
    ("POST", "/auth/login-links"),
    ("*", "/mcp"),
    ("*", "/mcp/*"),
)

# agno's default map plus the A2A interface's, which agno merges into its
# AuthMiddleware when the interface is on (an ``/a2a`` route exists only then).
_AGNO_SCOPE_MAPPINGS = {**get_default_scope_mappings(), **get_a2a_scope_mappings()}

# The rows of the scope matrix (``ixora sa scopes``), in order.
CATALOG_RESOURCES: tuple[str, ...] = (
    "agents",
    "approvals",
    "components",
    "config",
    "evals",
    "knowledge",
    "learnings",
    "memories",
    "metrics",
    "registry",
    "schedules",
    "service_accounts",
    "sessions",
    "teams",
    "traces",
    "workflows",
    "connections",
    "skills",
    "toolkits",
    "users",
    "vault",
)
CATALOG_ACTIONS: tuple[str, ...] = ("read", "write", "delete", "run")

PolicyKind = Literal["public", "ixora", "agno", "any_caller", "unmapped"]


@dataclass(frozen=True)
class Policy:
    kind: PolicyKind
    scopes: tuple[str, ...] = ()


def _matches(path: str, patterns: Sequence[str]) -> bool:
    """Whether ``path`` matches one of ``patterns``, as agno matches them."""
    return any(
        fnmatch.fnmatch(path, pattern) or fnmatch.fnmatch(path.rstrip("/"), pattern)
        for pattern in patterns
    )


def is_public(path: str) -> bool:
    """Whether ``path`` needs no credential."""
    if settings.runtime.runtime_env != "dev" and _matches(path, DEV_PUBLIC_PATHS):
        return False
    return _matches(path, (*PUBLIC_PATHS, *AGNO_PUBLIC_PATHS))


def route_policy(method: str, path: str) -> Policy:
    """The policy of ``method path`` (see the module docs)."""
    if is_public(path):
        return Policy("public")
    if _matches(path, DEV_PUBLIC_PATHS):
        return Policy("any_caller")
    if required := get_required_scopes_for_route(IXORA_SCOPE_MAPPINGS, method, path):
        return Policy("ixora", tuple(required))
    if required := get_required_scopes_for_route(_AGNO_SCOPE_MAPPINGS, method, path):
        return Policy("agno", tuple(required))
    if any(
        fnmatch.fnmatch(method, m) and fnmatch.fnmatch(path, p) for m, p in ANY_CALLER
    ):
        return Policy("any_caller")
    return Policy("unmapped")


def holds(caller_scopes: Sequence[str], scope: str) -> bool:
    """Whether ``caller_scopes`` cover ``scope``.

    A copy of agno's ``_caller_holds_scope`` (its service-account router), the
    rule agno applies when a caller grants scopes to a new service account: a
    per-resource scope (``agents:order-status:run``) is held through the same
    scope, a wildcard (``agents:*:run``), or the global scope (``agents:run``).
    """
    parsed = parse_scope(scope, admin_scope=ADMIN_SCOPE)
    if parsed.is_per_resource_scope and parsed.resource and parsed.action:
        return has_required_scopes(
            list(caller_scopes),
            [f"{parsed.resource}:{parsed.action}"],
            resource_type=parsed.resource,
            resource_id=parsed.resource_id,
            admin_scope=ADMIN_SCOPE,
        )
    return has_required_scopes(list(caller_scopes), [scope], admin_scope=ADMIN_SCOPE)


def missing_scopes(
    caller_scopes: Sequence[str], required: Sequence[str], path: str
) -> list[str]:
    """The scopes of ``required`` the caller lacks for ``path``.

    As in agno, a scope over the path's own agent, team or workflow is checked
    for that one (``agents:run`` on ``/agents/order-status/...`` is held
    through ``agents:order-status:run``).
    """
    resource_type, resource_id = get_resource_context_from_path(path)
    missing = []
    for scope in required:
        resource, _, action = scope.partition(":")
        wanted = (
            f"{resource}:{resource_id}:{action}"
            if resource_id and resource == resource_type
            else scope
        )
        if not holds(caller_scopes, wanted):
            missing.append(scope)
    return missing


def catalog(caller_scopes: Sequence[str]) -> list[dict[str, object]]:
    """The scope matrix: per resource, each action some route requires, with
    whether granting it is privileged and whether the caller holds it."""
    required = {
        scope
        for mapping in (_AGNO_SCOPE_MAPPINGS, IXORA_SCOPE_MAPPINGS)
        for scopes in mapping.values()
        for scope in scopes
    }
    rows: list[dict[str, object]] = []
    for resource in CATALOG_RESOURCES:
        actions = {
            action: {
                "scope": scope,
                "privileged": bool(get_privileged_scopes([scope], ADMIN_SCOPE)),
                "held": holds(caller_scopes, scope),
            }
            for action in CATALOG_ACTIONS
            if (scope := f"{resource}:{action}") in required
        }
        rows.append({"resource": resource, "actions": actions})
    return rows
