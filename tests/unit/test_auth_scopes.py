"""Route policy, the grant rule and the scope catalog, against agno's scope
vocabulary, with the shipped member role."""

from __future__ import annotations

import pytest
from agno.os.routers.service_accounts.router import _caller_holds_scope
from agno.os.scopes import (
    AgentOSScope,
    built_in_ids,
    get_default_scope_mappings,
    get_required_scopes_for_route,
    get_resource_context_from_path,
    has_required_scopes,
)
from agno.os.service_accounts import DEFAULT_SERVICE_ACCOUNT_SCOPES

from auth.roles import MEMBER_V1, TEMPLATES
from auth.scopes import (
    ADMIN_ONLY_SCOPES,
    AGNO_SCOPE_OVERRIDES,
    ADMIN_SCOPE,
    CATALOG_RESOURCES,
    IXORA_SCOPE_MAPPINGS,
    Policy,
    catalog,
    catalog_cells,
    holds,
    missing_scopes,
    readable,
    route_policy,
)

MEMBER = list(MEMBER_V1)


def test_admin_scope_is_agnos() -> None:
    assert ADMIN_SCOPE == AgentOSScope.ADMIN.value
    assert TEMPLATES["admin"].scopes == [ADMIN_SCOPE]


def test_member_role_holds_agnos_service_account_defaults() -> None:
    """agno's default service-account scopes, which agno grants only when the
    caller holds them, stay within the shipped member role."""
    assert set(DEFAULT_SERVICE_ACCOUNT_SCOPES) <= set(MEMBER)


# --------------------------------------------------------------------------
# holds: agno's grant rule
# --------------------------------------------------------------------------

_CALLERS = [
    [],
    [ADMIN_SCOPE],
    MEMBER,
    ["agents:run"],
    ["agents:*:run"],
    ["agents:order-status:run"],
    ["agents:order-status:read", "teams:read"],
    ["system:read"],
    ["connections:read"],
]
_SCOPES = [
    ADMIN_SCOPE,
    "agents:run",
    "agents:read",
    "agents:order-status:run",
    "agents:other:run",
    "agents:*:run",
    "teams:ops:run",
    "config:read",
    "config:write",
    "connections:read",
    "connections:run",
    "users:write",
    "vault:read",
    "service_accounts:write",
    "nonsense",
]


@pytest.mark.parametrize("caller", _CALLERS)
@pytest.mark.parametrize("scope", _SCOPES)
def test_holds_agrees_with_agnos_grant_rule(caller: list[str], scope: str) -> None:
    assert holds(caller, scope) == _caller_holds_scope(caller, scope, ADMIN_SCOPE)


def test_members_hold_the_toolkit_scopes() -> None:
    """Anyone adds toolkits; the handlers enforce ownership and the admin parts."""
    member = MEMBER
    assert all(holds(member, f"toolkits:{a}") for a in ("read", "write", "delete"))


def test_per_resource_scopes_are_grantable_from_the_member_role() -> None:
    member = MEMBER
    assert holds(member, "agents:order-status:run")
    assert holds(member, "teams:*:run")
    assert not holds(member, "agents:order-status:write")
    assert not holds(["agents:order-status:run"], "agents:run")


# --------------------------------------------------------------------------
# Route policy
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "kind", "scopes"),
    [
        ("GET", "/health", "public", ()),
        ("GET", "/docs", "public", ()),
        ("GET", "/openapi.json", "public", ()),
        ("GET", "/info", "public", ()),
        ("GET", "/mcp/server-card", "public", ()),
        ("POST", "/auth/login", "public", ()),
        ("POST", "/auth/token/", "public", ()),
        ("GET", "/agents/health", "agno", ("agents:read",)),
        ("GET", "/connections", "ixora", ("connections:read",)),
        ("GET", "/connections:default", "ixora", ("connections:read",)),
        ("PUT", "/connections:default", "ixora", ("connections:write",)),
        ("POST", "/connections/probe", "ixora", ("connections:write",)),
        ("POST", "/connections/bob/prod-ro/check", "ixora", ("connections:write",)),
        ("POST", "/connections/bob/prod-ro/explore", "ixora", ("connections:run",)),
        ("GET", "/connections/bob/prod-ro", "ixora", ("connections:read",)),
        ("DELETE", "/connections/prod-ro", "ixora", ("connections:delete",)),
        ("GET", "/toolkits", "ixora", ("toolkits:read",)),
        ("GET", "/toolkits/github", "ixora", ("toolkits:read",)),
        ("POST", "/toolkits", "ixora", ("toolkits:write",)),
        ("POST", "/toolkits/github/test", "ixora", ("toolkits:write",)),
        ("PATCH", "/toolkits/github", "ixora", ("toolkits:write",)),
        ("DELETE", "/toolkits/github", "ixora", ("toolkits:delete",)),
        ("PUT", "/agents/a/bindings", "ixora", ("connections:write",)),
        ("GET", "/agents/a/bindings", "agno", ("agents:read",)),
        ("GET", "/agents/a/runtime", "agno", ("agents:read",)),
        ("PUT", "/agents/a/model", "ixora", ("components:write",)),
        ("DELETE", "/agents/a/model", "agno", ("agents:delete",)),
        ("PATCH", "/teams/t/model", "agno", ("teams:write",)),
        ("POST", "/agents/a/versions/3/current", "ixora", ("components:write",)),
        ("POST", "/manifests:apply", "ixora", ("components:write",)),
        ("GET", "/secrets", "ixora", ("vault:read",)),
        ("POST", "/auth/users/bob:disable", "ixora", ("users:write",)),
        ("DELETE", "/auth/users/bob", "ixora", ("users:delete",)),
        ("POST", "/agents/a/runs/r/resume", "ixora", ("agents:run",)),
        ("POST", "/knowledge/content/c/refresh", "agno", ("knowledge:write",)),
        ("GET", "/queue/jobs", "ixora", (ADMIN_SCOPE,)),
        ("GET", "/models", "agno", ("config:read",)),
        ("POST", "/a2a/agents/a", "any_caller", ()),
        ("GET", "/a2a/teams/t/.well-known/agent-card.json", "any_caller", ()),
        ("GET", "/auth/roles", "any_caller", ()),
        ("GET", "/auth/roles/ops", "any_caller", ()),
        ("POST", "/auth/roles", "ixora", (ADMIN_SCOPE,)),
        ("PATCH", "/auth/roles/ops", "ixora", (ADMIN_SCOPE,)),
        ("DELETE", "/auth/roles/ops", "ixora", (ADMIN_SCOPE,)),
        ("POST", "/auth/roles/member:reset", "ixora", (ADMIN_SCOPE,)),
        ("GET", "/auth/service-accounts", "ixora", ("service_accounts:read",)),
        ("POST", "/auth/service-accounts", "ixora", ("service_accounts:write",)),
        ("PATCH", "/auth/service-accounts/ci", "ixora", ("service_accounts:write",)),
        ("GET", "/service-accounts", "agno", ("service_accounts:read",)),
        ("GET", "/auth/me", "any_caller", ()),
        ("POST", "/auth/login-links", "any_caller", ()),
        ("POST", "/mcp", "any_caller", ()),
        ("GET", "/mcp/sse", "any_caller", ()),
        ("GET", "/somewhere/new", "unmapped", ()),
        ("POST", "/auth/me", "unmapped", ()),
        ("GET", "/filesystem", "ixora", ("agents:read",)),
        ("GET", "/filesystem/", "ixora", ("agents:read",)),
        ("GET", "/filesystem/files", "ixora", ("agents:read",)),
        ("GET", "/filesystem/entries", "ixora", ("agents:read",)),
        ("GET", "/filesystem/content", "ixora", ("agents:read",)),
        ("GET", "/filesystem/search", "ixora", ("agents:read",)),
        ("GET", "/filesystem/namespaces", "ixora", ("agents:read",)),
        ("POST", "/filesystem/files/x/y", "unmapped", ()),
        ("GET", "/filesystems", "unmapped", ()),
        ("GET", "/file-stores", "ixora", ("agents:read",)),
        ("GET", "/file-stores/common1-perf", "ixora", ("agents:read",)),
        ("PUT", "/file-stores/common1-perf", "ixora", ("components:write",)),
    ],
)
def test_route_policy(
    method: str, path: str, kind: str, scopes: tuple[str, ...]
) -> None:
    assert route_policy(method, path) == Policy(kind, scopes)  # type: ignore[arg-type]


def test_agnos_gate_asks_no_scope_on_the_file_browser() -> None:
    """agno's own map gates it on ``filesystem:read``, which only ``admin``
    holds; the override leaves the caller middleware's ``agents:read``."""
    assert get_default_scope_mappings()["GET /filesystem/*"] == ["filesystem:read"]
    assert AGNO_SCOPE_OVERRIDES == {"GET /filesystem/*": []}


def test_the_runtime_listing_lists_agents() -> None:
    assert route_policy("GET", "/agents:runtime") == Policy(
        "ixora", ("agents:read",), "agents"
    )
    assert route_policy("GET", "/toolsets").listing is None


@pytest.mark.parametrize(
    ("held", "ids"),
    [
        (["agents:a:read", "agents:b:read"], {"a", "b"}),
        (["agents:a:read", "agents:b:run"], {"a"}),
        (["agents:*:read"], {"*"}),
        (["agents:read"], {"*"}),
        # "*" is every agent that is not built in; an admin reads those too.
        ([ADMIN_SCOPE], {"*", *built_in_ids("agents")}),
        (["agents:run", "teams:read", "sessions:read"], set()),
        ([], set()),
    ],
)
def test_readable(held: list[str], ids: set[str]) -> None:
    assert readable(held, "agents") == ids


def test_ixora_patterns_are_ordered_so_none_shadows_a_later_one() -> None:
    """Every key is reached by its own path: no earlier pattern captures it."""
    for key in IXORA_SCOPE_MAPPINGS:
        method, pattern = key.split(" ", 1)
        path = pattern.replace("*", "x")
        assert (
            get_required_scopes_for_route(IXORA_SCOPE_MAPPINGS, method, path)
            == (IXORA_SCOPE_MAPPINGS[key])
        ), key


# agno 3.1 rewrites a required scope to the path's own agent, team or workflow
# only when it is of the path's own family (agent/team/workflow ``read``,
# ``run``, ...). A route under ``/agents/{id}`` that needs another family's
# scope is checked as written, so ``agents:<id>:read`` never stands in for
# ``sessions:read``. ixora's own route gate (``missing_scopes``) must decide
# exactly as agno's does.
_HELD = [
    [],
    [ADMIN_SCOPE],
    ["agents:read"],
    ["agents:run"],
    ["agents:*:run"],
    ["agents:order-status:read"],
    ["agents:order-status:run", "sessions:read"],
    ["agents:order-status:read", "connections:write"],
    ["sessions:order-status:read", "connections:order-status:write"],
    ["teams:ops:run"],
    ["sessions:read"],
    ["connections:write"],
]
_ROUTES = [
    ("/agents", ("agents:read",)),
    ("/agents/order-status", ("agents:read",)),
    ("/agents/other", ("agents:read",)),
    ("/agents/order-status/runs", ("agents:run",)),
    ("/agents/order-status/runs", ("sessions:read",)),
    ("/agents/order-status/bindings", ("connections:write",)),
    ("/agents/order-status/model", ("components:write",)),
    ("/teams/ops/runs", ("teams:run",)),
    ("/teams/ops/runs", ("agents:run",)),
    ("/sessions", ("sessions:read",)),
]


@pytest.mark.parametrize("held", _HELD)
@pytest.mark.parametrize(("path", "required"), _ROUTES)
def test_the_route_gate_decides_as_agno_does(
    held: list[str], path: str, required: tuple[str, ...]
) -> None:
    resource_type, resource_id = get_resource_context_from_path(path)

    agno_allows = has_required_scopes(
        held,
        list(required),
        resource_type=resource_type,
        resource_id=resource_id,
        admin_scope=ADMIN_SCOPE,
    )

    assert (missing_scopes(held, required, path) == []) is agno_allows


def test_a_per_agent_scope_does_not_stand_in_for_another_family() -> None:
    held = ["agents:order-status:read"]
    path = "/agents/order-status/runs"

    assert missing_scopes(held, ("agents:read",), path) == []
    assert missing_scopes(held, ("agents:read",), "/agents/other/runs") == [
        "agents:read"
    ]
    assert missing_scopes(held, ("sessions:read",), path) == ["sessions:read"]


def test_missing_scopes_checks_the_paths_own_agent() -> None:
    per_agent = ["agents:order-status:run"]
    run = ("agents:run",)

    assert missing_scopes(per_agent, run, "/agents/order-status/runs/r/resume") == []
    assert missing_scopes(per_agent, run, "/agents/other/runs/r/resume") == [
        "agents:run"
    ]
    # A scope over another family is checked as it is.
    assert missing_scopes(per_agent, ("components:write",), "/agents/a/model") == [
        "components:write"
    ]


# --------------------------------------------------------------------------
# The scope catalog
# --------------------------------------------------------------------------


def _matrix(rows: list[dict[str, object]]) -> dict[str, dict[str, object]]:
    return {str(row["resource"]): row["actions"] for row in rows}  # type: ignore[misc]


def test_catalog_rows_follow_the_matrix() -> None:
    rows = catalog(MEMBER)

    assert [row["resource"] for row in rows] == list(CATALOG_RESOURCES)
    actions = {name: sorted(cells) for name, cells in _matrix(rows).items()}
    assert actions["agents"] == ["delete", "read", "run", "write"]
    assert actions["config"] == ["read", "write"]
    assert actions["registry"] == ["read"]
    assert actions["traces"] == ["read"]
    assert actions["service_accounts"] == ["delete", "read", "write"]
    assert actions["connections"] == ["delete", "read", "run", "write"]
    assert actions["users"] == ["delete", "read", "write"]
    assert actions["vault"] == ["delete", "read", "write"]


def test_catalog_marks_privileged_and_held_cells() -> None:
    member = _matrix(catalog(MEMBER))
    admin = _matrix(catalog([ADMIN_SCOPE]))

    assert member["agents"]["run"] == {
        "scope": "agents:run",
        "privileged": False,
        "reserved": False,
        "held": True,
    }
    assert member["agents"]["write"] == {
        "scope": "agents:write",
        "privileged": True,
        "reserved": False,
        "held": False,
    }
    assert member["service_accounts"]["read"]["privileged"] is True  # type: ignore[index]
    assert member["connections"]["run"]["held"] is True  # type: ignore[index]
    assert member["users"]["read"]["held"] is False  # type: ignore[index]
    assert all(
        cell["held"]  # type: ignore[index]
        for cells in admin.values()
        for cell in cells.values()  # type: ignore[attr-defined]
    )


def test_catalog_marks_the_admin_only_cells_reserved() -> None:
    reserved = {
        cell["scope"]  # type: ignore[index]
        for row in catalog([])
        for cell in row["actions"].values()  # type: ignore[attr-defined]
        if cell["reserved"]  # type: ignore[index]
    }

    # agent_os:admin is no cell of the matrix.
    assert reserved == set(ADMIN_ONLY_SCOPES) - {ADMIN_SCOPE}


def test_catalog_cells_are_the_matrix() -> None:
    cells = {
        f"{row['resource']}:{action}"
        for row in catalog([])
        for action in row["actions"]  # type: ignore[attr-defined]
    }

    assert catalog_cells() == cells
    assert {"agents:run", "connections:run", "vault:delete"} <= cells
    assert "agents:x:run" not in cells and ADMIN_SCOPE not in cells
    # Every member scope is a cell: the member role validates as a role.
    assert set(MEMBER) <= cells


def test_agnos_role_api_reads_are_admin_only() -> None:
    assert route_policy("GET", "/authz/roles") == Policy("ixora", (ADMIN_SCOPE,))
    assert route_policy("GET", "/authz/audit") == Policy("ixora", (ADMIN_SCOPE,))
    assert route_policy("POST", "/authz/roles").kind == "unmapped"
