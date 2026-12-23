"""Scopes, and the scope each route requires.

The admin scope is agno's own ``agent_os:admin``: agno treats a caller holding
it as an admin, and so does ixora (``Principal.is_admin``). Which scopes a role
grants lives in agno's role store (:mod:`auth.roles`).

Every route has exactly one policy, looked up in this order:

1. **public** (:data:`PUBLIC_PATHS` and agno's own public paths, the API
   description and ``/info`` included): no caller;
2. **ixora** (:data:`IXORA_SCOPE_MAPPINGS`): ixora's caller middleware checks
   the scopes, since agno's ``Authorization`` takes no extra mappings;
3. **agno** (agno's default map): agno's ``AuthMiddleware`` checked them;
4. **any caller** (:data:`ANY_CALLER`): authenticated, no scope at the gate;
5. **unmapped**: admins only (``403 route_unmapped`` for everyone else).

Map lookups follow agno's rules: an exact ``METHOD /path`` key first, then
fnmatch patterns in insertion order, where ``*`` also matches ``/``. Paths are
relative to the AgentOS mount (``/agents``, never ``/full/agents``).
"""

from __future__ import annotations

import fnmatch
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from typing import Literal

from agno.os.config import MCP_SERVER_CARD_PATH
from agno.os.scopes import (
    get_accessible_resource_ids,
    get_default_scope_mappings,
    get_required_scopes_for_route,
    get_resource_context_from_path,
    has_required_scopes,
    parse_scope,
)
from agno.os.service_accounts import get_privileged_scopes


ADMIN_SCOPE = "agent_os:admin"

# Admin-equivalent scopes: only the admin role holds them, through
# agent_os:admin, and no role may name them. users:write resets a peer's
# password; config:write repoints model providers (every prompt goes there);
# vault:write and vault:delete replace or drop instance secrets.
ADMIN_ONLY_SCOPES: tuple[str, ...] = (
    ADMIN_SCOPE,
    "users:write",
    "users:delete",
    "config:write",
    "vault:write",
    "vault:delete",
)

# Reached with no credential. Passed to agno as ``excluded_route_paths``; agno
# adds its own defaults (:data:`AGNO_PUBLIC_PATHS`).
PUBLIC_PATHS: tuple[str, ...] = (
    "/auth/login",
    "/auth/token",
    "/auth/logout",
    "/healthz",
    "/favicon.ico",
)

# The routes of the chat interfaces mounted at this boot (interfaces.slack):
# exact paths, each verified by the interface itself (Slack's request
# signature). agno's AuthMiddleware lets the interface's prefix through.
INTERFACE_PATHS: set[str] = set()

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


# agno's read-only file browser: the stores of the agents a caller may read
# (a manifest agent's ``filesystem``, filesystems.attach) and the Company files.
# agno gates it on ``filesystem:read``, which only ``admin`` holds; ixora gates
# it on ``agents:read`` (:data:`IXORA_SCOPE_MAPPINGS`) and leaves the rest to
# agno's router: only agents the caller may read, a user store in the caller's
# own partition, Company files within the caller's Company access.
FILESYSTEM_PATHS: tuple[str, ...] = ("/filesystem", "/filesystem/*")

_HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")

IXORA_SCOPE_MAPPINGS: dict[str, list[str]] = {
    # Stored IBM i connections. A ref may hold a '/' (owner/name).
    "GET /connections": ["connections:read"],
    "POST /connections": ["connections:write"],
    "POST /connections/probe": ["connections:write"],
    "POST /connections/*/check": ["connections:write"],
    # Read-only SQL as the caller's own connection.
    "POST /connections/*/explore": ["connections:run"],
    "GET /connections/*": ["connections:read"],
    "PATCH /connections/*": ["connections:write"],
    "DELETE /connections/*": ["connections:delete"],
    # Every listed agent's runtime view; one agent's is agno's GET /agents/*.
    "GET /agents:runtime": ["agents:read"],
    # The handlers allow only the agent's owner or an admin.
    "PUT /agents/*/model": ["components:write"],
    "PUT /agents/*/approval-mode": ["components:write"],
    "POST /agents/*/versions/*/current": ["components:write"],
    # ixora/v3 sources: connect now, or run one Toolbox tool without a model.
    "POST /agents/*/sources:check": ["components:write"],
    "POST /agents/*/tools/*:call": ["components:write"],
    "POST /manifests:apply": ["components:write"],
    "POST /manifests:diff": ["components:read"],
    "GET /manifests/schema": ["components:read"],
    "POST /teams:apply": ["components:write"],
    "POST /teams:diff": ["components:read"],
    "GET /teams/*/members": ["teams:read"],
    "GET /toolsets": ["agents:read"],
    "GET /toolbox/prebuilt": ["agents:read"],
    "GET /toolbox/prebuilt/*": ["agents:read"],
    "GET /toolsets/*": ["agents:read"],
    "GET /skills": ["skills:read"],
    "GET /skills/*": ["skills:read"],
    "POST /skills": ["skills:write"],
    "DELETE /skills/*": ["skills:delete"],
    # agno's file browser (FILESYSTEM_PATHS): agno filters by agent, user and
    # Company access.
    "GET /filesystem/*": ["agents:read"],
    "GET /filesystem": ["agents:read"],
    # Shared file stores (filesystems.router): the handler lets only a store's
    # owner or an admin make it private or open.
    "GET /file-stores": ["agents:read"],
    "GET /file-stores/*": ["agents:read"],
    "PUT /file-stores/*": ["components:write"],
    # External MCP servers. The handlers enforce ownership, and that only an
    # admin shares one or points it at a private address.
    "GET /toolkits": ["toolkits:read"],
    "POST /toolkits/*/test": ["toolkits:write"],
    "GET /toolkits/*": ["toolkits:read"],
    "POST /toolkits": ["toolkits:write"],
    "PATCH /toolkits/*": ["toolkits:write"],
    "DELETE /toolkits/*": ["toolkits:delete"],
    # Knowledge bases (knowledge.bases): shared, so anyone with the knowledge
    # scopes creates, changes and removes one; the built-in ones are refused.
    "GET /knowledge-bases": ["knowledge:read"],
    "GET /knowledge-bases/*": ["knowledge:read"],
    "POST /knowledge-bases": ["knowledge:write"],
    "POST /knowledge-bases/*/embedder": ["knowledge:write"],
    "PATCH /knowledge-bases/*": ["knowledge:write"],
    "DELETE /knowledge-bases/*": ["knowledge:delete"],
    # Learned knowledge by namespace and promotion into the instance base
    # (learning.router): agno's learnings scopes; the handlers allow promotion
    # to admins only and list only what the caller may read.
    "GET /learnings/knowledge": ["learnings:read"],
    "POST /learnings/knowledge/*": ["learnings:write"],
    "POST /learnings/*": ["learnings:write"],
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
    # The knowledge bases' embedder, read like the default model.
    "GET /models/embedder": ["config:read"],
    # The instance default approval mode, likewise.
    "GET /approval-mode": ["config:read"],
    "PUT /approval-mode": ["config:write"],
    "DELETE /approval-mode": ["config:write"],
    "DELETE /models/*": ["config:write"],
    "GET /secrets": ["vault:read"],
    "GET /vault/status": ["vault:read"],
    "PUT /secrets/*": ["vault:write"],
    "POST /vault/rotate": ["vault:write"],
    "DELETE /secrets/*": ["vault:delete"],
    # Chat interface bots: each is two instance secrets.
    "GET /interfaces": ["vault:read"],
    "PUT /interfaces/*": ["vault:write"],
    "DELETE /interfaces/*": ["vault:delete"],
    # Agents and teams published as MCP tools (app.mcp_tools): the handlers
    # allow only the component's owner or an admin; anyone lists (ANY_CALLER).
    "POST /mcp-tools": ["components:write"],
    "PATCH /mcp-tools/*": ["components:write"],
    "DELETE /mcp-tools/*": ["components:write"],
    "PUT /mcp-tools:builtin": ["config:write"],
    # os.agno.com: its key decides who signs in as each user.
    "GET /auth/control-plane": [ADMIN_SCOPE],
    "PUT /auth/control-plane": [ADMIN_SCOPE],
    "DELETE /auth/control-plane": [ADMIN_SCOPE],
    "GET /auth/users": ["users:read"],
    "POST /auth/users": ["users:write"],
    "PATCH /auth/users/*": ["users:write"],
    "POST /auth/users/*": ["users:write"],
    "DELETE /auth/users/*": ["users:delete"],
    # Role writes (POST /auth/roles/*: reset); the handlers also refuse a
    # service account. Any caller reads roles.
    "POST /auth/roles": [ADMIN_SCOPE],
    "PATCH /auth/roles/*": [ADMIN_SCOPE],
    "DELETE /auth/roles/*": [ADMIN_SCOPE],
    "POST /auth/roles/*": [ADMIN_SCOPE],
    # Service accounts holding a role; agno's own POST /service-accounts is
    # refused (the caller middleware), its list and revoke stay.
    "GET /auth/service-accounts": ["service_accounts:read"],
    "POST /auth/service-accounts": ["service_accounts:write"],
    "PATCH /auth/service-accounts/*": ["service_accounts:write"],
    # agno's role API: reads are admin-only, and the caller middleware refuses
    # every write (ixora's own routes change roles).
    "GET /authz/*": [ADMIN_SCOPE],
    # agno routes its default map leaves out. Resume, fork and compact also
    # check the run scope inside agno's handlers.
    "POST /agents/*/runs/*/resume": ["agents:run"],
    "POST /agents/*/sessions/*/fork": ["agents:run"],
    "POST /agents/*/sessions/*/compact": ["agents:run"],
    "POST /teams/*/runs/*/resume": ["teams:run"],
    "POST /teams/*/sessions/*/fork": ["teams:run"],
    "POST /teams/*/sessions/*/compact": ["teams:run"],
    "POST /workflows/*/runs/*/resume": ["workflows:run"],
    # Company's typed attention items and their counts (agno 3.3.1). agno's
    # map has only GET /company/attention, which asks tasks:read; the handler
    # itself also accepts projects:read and filters what it returns.
    "GET /company/attention/*": ["tasks:read"],
    # The durable run queue's operator routes (on with IXORA_DURABLE_QUEUE;
    # agno's 503 placeholder without it). agno's own route dependency also
    # requires the admin scope; its default map has no entry.
    **{
        f"{method} {path}": [ADMIN_SCOPE]
        for method in _HTTP_METHODS
        for path in ("/queue", "/queue/*")
    },
}

# ixora's listings of agents, teams or workflows, with the kind each lists. As
# in agno's own listings (``GET /agents``), a caller without the global read
# scope who may read some of them (``agents:<id>:read``) is let through and
# sees only those (:func:`readable`); one who may read none gets ``403
# insufficient_scope``.
LISTINGS: dict[str, str] = {"GET /agents:runtime": "agents"}

# Authenticated, no scope: who-am-I, the scope catalog, the roles the caller
# may see, a person's own login link, the published MCP tools they may run, and
# MCP. Each MCP tool checks the scopes of the REST route it stands
# for: agno's built-in tools themselves, ixora's run tools and the published
# tools through the same agno helpers (app/mcp_runs.py). A custom MCP tool
# without that gate is open to
# every authenticated caller. The A2A interface (on only with A2A_INTERFACE)
# maps no scope: agno authorizes each A2A method inside its route
# (``agents:read`` or ``agents:run`` on the entity).
ANY_CALLER: tuple[tuple[str, str], ...] = (
    ("GET", "/auth/me"),
    ("GET", "/auth/scopes"),
    ("GET", "/auth/roles"),
    ("GET", "/auth/roles/*"),
    ("POST", "/auth/login-links"),
    # Shows only the tools the caller may run (app.mcp_tools).
    ("GET", "/mcp-tools"),
    ("*", "/mcp"),
    ("*", "/mcp/*"),
    ("*", "/a2a/*"),
)

# agno's default map, which its AuthMiddleware checks, with the /company
# routes. They exist only with IXORA_COMPANY on; the map holds them either
# way, so the scope catalog and the member role do not depend on the flag.
_AGNO_SCOPE_MAPPINGS = get_default_scope_mappings(company=True)

# The rows of the scope matrix (``ixora roles scopes``), in order.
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
    "company",
    "goals",
    "sources",
    "routines",
    "projects",
    "tasks",
    "wiki",
    "decisions",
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
    # The kind an ixora listing lists (:data:`LISTINGS`).
    listing: str | None = None


def _matches(path: str, patterns: Sequence[str]) -> bool:
    """Whether ``path`` matches one of ``patterns``, as agno matches them."""
    return any(
        fnmatch.fnmatch(path, pattern) or fnmatch.fnmatch(path.rstrip("/"), pattern)
        for pattern in patterns
    )


# Written into ``app.state.scope_mappings``, the map agno's ``AuthMiddleware``
# reads, over its own entries (``app.factory.ungate_filesystem_paths``): no
# scope at agno's gate on its file browser (:data:`FILESYSTEM_PATHS`), whose
# ``filesystem:read`` only ``admin`` holds; ixora's caller middleware asks
# ``agents:read`` there instead. agno still authenticates the request.
AGNO_SCOPE_OVERRIDES: dict[str, list[str]] = {
    route: []
    for route in _AGNO_SCOPE_MAPPINGS
    if _matches(route.split(" ", 1)[1], FILESYSTEM_PATHS)
}


def is_public(path: str) -> bool:
    """Whether ``path`` needs no credential."""
    return (
        _matches(path, (*PUBLIC_PATHS, *AGNO_PUBLIC_PATHS))
        or path.rstrip("/") in INTERFACE_PATHS
    )


def route_policy(method: str, path: str) -> Policy:
    """The policy of ``method path`` (see the module docs)."""
    if is_public(path):
        return Policy("public")
    if required := get_required_scopes_for_route(IXORA_SCOPE_MAPPINGS, method, path):
        return Policy("ixora", tuple(required), LISTINGS.get(f"{method} {path}"))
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


def readable(caller_scopes: Sequence[str], kind: str) -> set[str]:
    """The ids of the agents, teams or workflows (``kind``) the caller may
    read, as agno's listings count them. ``"*"`` stands for every one that is
    not built in, through the global, wildcard or admin scope; a built-in
    (``agno.os.scopes.built_in_ids``) is listed by its id."""
    return get_accessible_resource_ids(
        list(caller_scopes), kind, admin_scope=ADMIN_SCOPE, action="read"
    )


@cache
def catalog_cells() -> frozenset[str]:
    """The cells of the scope matrix: each ``resource:action`` of
    :data:`CATALOG_RESOURCES` and :data:`CATALOG_ACTIONS` that some route
    requires."""
    required = {
        scope
        for mapping in (_AGNO_SCOPE_MAPPINGS, IXORA_SCOPE_MAPPINGS)
        for scopes in mapping.values()
        for scope in scopes
    }
    return frozenset(
        scope
        for resource in CATALOG_RESOURCES
        for action in CATALOG_ACTIONS
        if (scope := f"{resource}:{action}") in required
    )


def catalog(caller_scopes: Sequence[str]) -> list[dict[str, object]]:
    """The scope matrix: per resource, each action some route requires, with
    whether granting it is privileged, whether it belongs to the admin role
    only (:data:`ADMIN_ONLY_SCOPES`), and whether the caller holds it."""
    cells = catalog_cells()
    rows: list[dict[str, object]] = []
    for resource in CATALOG_RESOURCES:
        actions = {
            action: {
                "scope": scope,
                "privileged": bool(get_privileged_scopes([scope], ADMIN_SCOPE)),
                "reserved": scope in ADMIN_ONLY_SCOPES,
                "held": holds(caller_scopes, scope),
            }
            for action in CATALOG_ACTIONS
            if (scope := f"{resource}:{action}") in cells
        }
        rows.append({"resource": resource, "actions": actions})
    return rows
