"""What agno's authorization does to ixora's callers, on the real app.

The app is the one ``app.factory.create_agent_os`` builds in token mode (two
code agents, agno's role store with the shipped roles, on a SQLite database),
called with real access JWTs and service-account tokens. agno enforces these
rules itself; the tests pin that the roles and service-account scopes ixora
hands out meet them:

- a member's token carries no scopes: agno decides by their role, and agno's
  gates that read ``request.state.scopes`` see the role's;
- agno's ``/authz`` role API is mounted, admin-only to read, refused to write;
- ``/filesystem/*`` asks ``agents:read`` at ixora's caller middleware (agno's
  gate, ``filesystem:read``, asks nothing there), so a member reaches agno's
  handlers, which filter by agent, user and Company access;
- an eval needs ``run`` on its target agent or team, besides ``evals:write``;
- ``GET /config`` lists only the agents the caller may read;
- an A2A method needs ``read`` (``tasks/get``) or ``run`` (``message/send``)
  on the agent its route serves: ixora maps no scope on ``/a2a/*``;
- ``POST /components`` refuses an id agno reserves for its managers;
- a stored external-SDK agent is never served or run on the host.
"""

from __future__ import annotations

from collections.abc import Callable
from uuid import uuid4

import pytest
from agno.agent import Agent
from agno.os import AgentOS
from fastapi import FastAPI
from fastapi.testclient import TestClient

from auth.principals import Principal
from tests.http.conftest import Callers

ORDERS = "order-status"
BILLING = "billing"

MEMBER = Principal(uuid4(), "alice", "member", False, credential_id=str(uuid4()))
ADMIN = Principal(uuid4(), "admin", "admin", True, credential_id=str(uuid4()))
ACCOUNT = Principal(
    uuid4(), "alice", "member", False, via="sa:ci", credential_id=str(uuid4())
)


@pytest.fixture
def client(
    build: Callable[..., FastAPI], callers: Callers, monkeypatch: pytest.MonkeyPatch
) -> TestClient:
    # The tests mint service accounts in a stand-in verifier, not in agno's
    # table: give AgentOS that verifier.
    monkeypatch.setattr(
        AgentOS, "_get_service_account_verifier", lambda self: callers.verifier
    )
    agents = [Agent(id=ORDERS, name=ORDERS), Agent(id=BILLING, name=BILLING)]
    return TestClient(build(agents=agents))


def _as(callers: Callers, principal: Principal, *scopes: str) -> dict[str, str]:
    return callers.headers(principal, list(scopes) if scopes else None)


# --------------------------------------------------------------------------
# Roles: a member's token carries no scopes
# --------------------------------------------------------------------------


def test_a_member_schedules_a_run_through_the_role(
    client: TestClient, callers: Callers, monkeypatch: pytest.MonkeyPatch
) -> None:
    """agno's schedule gate reads ``request.state.scopes``: the role's, put
    there by the caller middleware, hold ``agents:run``."""
    import runtime.guard

    # ixora's own check that the target's slots are bound reads Postgres.
    monkeypatch.setattr(
        runtime.guard, "_schedule_refusal", lambda body, _id, request: None
    )
    response = client.post(
        "/schedules",
        json={
            "name": "nightly",
            "cron_expr": "0 9 * * *",
            "endpoint": f"/agents/{ORDERS}/runs",
            "method": "POST",
        },
        headers=_as(callers, MEMBER),
    )

    assert response.status_code == 201, response.text


def test_a_member_lists_agents_through_the_role(
    client: TestClient, callers: Callers
) -> None:
    assert client.get("/agents", headers=_as(callers, MEMBER)).status_code == 200
    assert client.get("/secrets", headers=_as(callers, MEMBER)).json()["error_id"] == (
        "insufficient_scope"
    )


def test_agnos_role_api_reads_for_admins_and_refuses_writes(
    client: TestClient, callers: Callers
) -> None:
    admin, member = _as(callers, ADMIN), _as(callers, MEMBER)

    listed = client.get("/authz/roles", headers=admin)
    assert listed.status_code == 200, listed.text
    slugs = {role["slug"] for role in listed.json()["data"]}
    assert {"role:admin", "role:member"} <= slugs

    refused = client.get("/authz/roles", headers=member)
    assert (refused.status_code, refused.json()["error_id"]) == (
        403,
        "insufficient_scope",
    )
    created = client.post(
        "/authz/roles", json={"slug": "role:ops", "name": "ops"}, headers=admin
    )
    assert (created.status_code, created.json()["error_id"]) == (
        403,
        "authz_read_only",
    )


# --------------------------------------------------------------------------
# /filesystem: agents:read at the gate, then agno's handler decides
# --------------------------------------------------------------------------

FILESYSTEM_ROUTES = [
    "/filesystem/namespaces",
    "/filesystem/files",
    f"/filesystem/files?agent_id={ORDERS}",
    "/filesystem/entries?namespace=x",
    "/filesystem/content?namespace=x&path=a",
    "/filesystem/search?namespace=x&query=a",
]
ADMIN_ACCOUNT = Principal(
    ADMIN.id, "admin", "admin", True, via="sa:ops", credential_id=str(uuid4())
)


@pytest.fixture
def handlers(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The calls agno's filesystem handlers make first: each lists the agents
    to look in, which builds every stored agent."""
    import agno.os.routers.filesystem.router as filesystem

    calls: list[str] = []

    async def _agent_ids(*args: object, **kwargs: object) -> list[str]:
        calls.append("agent_ids")
        return []

    async def _resolve(*args: object, **kwargs: object) -> None:
        from fastapi import HTTPException

        calls.append("resolve")
        raise HTTPException(status_code=404, detail="Filesystem not found")

    monkeypatch.setattr(filesystem, "_get_global_filesystem_agent_ids", _agent_ids)
    monkeypatch.setattr(filesystem, "_resolve_filesystem", _resolve)
    return calls


def _reached(response: object, handlers: list[str]) -> None:
    assert response.status_code not in (401, 403)  # type: ignore[attr-defined]
    assert handlers


@pytest.mark.parametrize("route", FILESYSTEM_ROUTES)
@pytest.mark.parametrize(
    ("principal", "scopes"),
    [
        (ADMIN, ()),
        (ADMIN_ACCOUNT, ("agent_os:admin",)),
        (MEMBER, ()),
        (ACCOUNT, ("agents:read", "sessions:read")),
    ],
    ids=["admin", "admin service account", "member", "member service account"],
)
def test_a_caller_who_reads_agents_reaches_the_filesystem(
    client: TestClient,
    callers: Callers,
    handlers: list[str],
    route: str,
    principal: Principal,
    scopes: tuple[str, ...],
) -> None:
    """A member holds no ``filesystem:read``; agno's gate asks none there,
    and ixora's asks ``agents:read``, which every role holds."""
    response = client.get(route, headers=_as(callers, principal, *scopes))

    _reached(response, handlers)


def test_an_account_without_agents_read_is_refused_the_filesystem(
    client: TestClient, callers: Callers, handlers: list[str]
) -> None:
    response = client.get(
        "/filesystem/files", headers=_as(callers, ACCOUNT, "sessions:read")
    )

    assert (response.status_code, response.json()["error_id"]) == (
        403,
        "insufficient_scope",
    )
    assert handlers == []


def test_the_filesystem_still_needs_a_credential(
    client: TestClient, handlers: list[str]
) -> None:
    """agno's gate still authenticates the request."""
    assert client.get("/filesystem/files").status_code == 401
    assert handlers == []


def test_a_mounted_instance_serves_the_filesystem(
    build: Callable[..., FastAPI], callers: Callers, handlers: list[str]
) -> None:
    """An AgentOS app mounted under a path prefix (``/full/filesystem/files``)."""
    parent = FastAPI()
    parent.mount("/full", build(agents=[Agent(id=ORDERS, name=ORDERS)]))

    response = TestClient(parent).get(
        "/full/filesystem/files", headers=_as(callers, MEMBER)
    )

    _reached(response, handlers)


def test_none_mode_serves_the_filesystem(
    build: Callable[..., FastAPI],
    handlers: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every request there runs as the local admin."""
    monkeypatch.setenv("IXORA_AUTH", "none")
    app = build(agents=[Agent(id=ORDERS, name=ORDERS)])

    response = TestClient(app, base_url="http://localhost").get("/filesystem/files")

    _reached(response, handlers)


# --------------------------------------------------------------------------
# POST /eval-runs: run on the target, besides evals:write
# --------------------------------------------------------------------------

_EVAL = {
    "agent_id": "ghost",
    "eval_type": "accuracy",
    "input": "q",
    "expected_output": "a",
}


@pytest.mark.parametrize(
    ("scopes", "status"),
    [
        pytest.param(["evals:write"], 403, id="no run scope"),
        pytest.param(["evals:write", "agents:ghost:read"], 403, id="read is not run"),
        pytest.param(["evals:write", "agents:other:run"], 403, id="run on another"),
        pytest.param(["evals:write", "agents:ghost:run"], 404, id="run on the target"),
        pytest.param(["evals:write", "agents:*:run"], 404, id="run on every agent"),
        pytest.param(["evals:write", "agents:run"], 404, id="global run"),
    ],
)
def test_an_eval_needs_run_on_its_target(
    client: TestClient, callers: Callers, scopes: list[str], status: int
) -> None:
    """The gate precedes the target lookup: the target is no agent, so a caller
    it lets through gets ``404 Agent not found`` and runs nothing."""
    response = client.post(
        "/eval-runs", json=_EVAL, headers=_as(callers, ACCOUNT, *scopes)
    )

    assert response.status_code == status
    if status == 403:
        assert response.json()["detail"] == "Access denied to run this agent"
    else:
        assert response.json()["detail"] == "Agent with id 'ghost' not found"


def test_a_member_may_run_an_eval(client: TestClient, callers: Callers) -> None:
    """The member bundle holds ``evals:write`` and ``agents:run``."""
    response = client.post("/eval-runs", json=_EVAL, headers=_as(callers, MEMBER))

    assert response.status_code == 404


# --------------------------------------------------------------------------
# GET /config: only what the caller may read
# --------------------------------------------------------------------------


def _config_agents(client: TestClient, headers: dict[str, str]) -> list[str]:
    response = client.get("/config", headers=headers)
    assert response.status_code == 200, response.text
    return sorted(agent["id"] for agent in response.json()["agents"])


def test_an_account_for_one_agent_sees_only_that_agent_in_the_config(
    client: TestClient, callers: Callers
) -> None:
    one = _as(callers, ACCOUNT, "config:read", f"agents:{ORDERS}:read")

    assert _config_agents(client, one) == [ORDERS]


def test_an_account_without_agent_read_sees_no_agents_in_the_config(
    client: TestClient, callers: Callers
) -> None:
    assert _config_agents(client, _as(callers, ACCOUNT, "config:read")) == []


@pytest.mark.parametrize("principal", [MEMBER, ADMIN], ids=["member", "admin"])
def test_members_and_admins_see_every_agent_in_the_config(
    client: TestClient, callers: Callers, principal: Principal
) -> None:
    assert _config_agents(client, _as(callers, principal)) == [BILLING, ORDERS]


# --------------------------------------------------------------------------
# /a2a: agno authorizes each A2A method inside its route
# --------------------------------------------------------------------------


@pytest.fixture
def a2a(
    build: Callable[..., FastAPI], callers: Callers, monkeypatch: pytest.MonkeyPatch
) -> TestClient:
    monkeypatch.setattr(
        AgentOS, "_get_service_account_verifier", lambda self: callers.verifier
    )
    agents = [Agent(id=ORDERS, name=ORDERS), Agent(id=BILLING, name=BILLING)]
    return TestClient(build(agents=agents, a2a_interface=True))


def _rpc(method: str, params: dict[str, object]) -> dict[str, object]:
    return {"jsonrpc": "2.0", "id": "1", "method": method, "params": params}


# An empty ``message/send`` passes agno's check but fails the A2A server's
# validation, so a caller let through gets a JSON-RPC error and nothing runs.
_SEND = _rpc("message/send", {})
_GET_TASK = _rpc("tasks/get", {"id": "missing"})
_ALLOWED = {"message/send": -32600, "tasks/get": -32001}  # invalid request, no task


@pytest.mark.parametrize(
    ("principal", "scopes", "allowed"),
    [
        pytest.param(MEMBER, (), {"message/send", "tasks/get"}, id="member"),
        pytest.param(ACCOUNT, ("sessions:read",), set(), id="no agent scope"),
        pytest.param(ACCOUNT, ("agents:read",), {"tasks/get"}, id="read only"),
        pytest.param(ACCOUNT, ("agents:run",), {"message/send"}, id="run"),
        pytest.param(
            ACCOUNT, (f"agents:{ORDERS}:run",), {"message/send"}, id="run on it"
        ),
        pytest.param(ACCOUNT, (f"agents:{BILLING}:run",), set(), id="run on another"),
    ],
)
def test_an_a2a_method_needs_its_scope_on_the_agent(
    a2a: TestClient,
    callers: Callers,
    principal: Principal,
    scopes: tuple[str, ...],
    allowed: set[str],
) -> None:
    """ixora's gate lets any caller reach ``/a2a/*`` (no scope is mapped
    there); agno's in-route check asks ``read`` for ``tasks/get`` and ``run``
    for ``message/send``, on the agent the route serves."""
    headers = _as(callers, principal, *scopes)

    for body, action in ((_SEND, "run"), (_GET_TASK, "read")):
        response = a2a.post(f"/a2a/agents/{ORDERS}", json=body, headers=headers)
        if body["method"] in allowed:
            assert response.status_code == 200, response.text
            assert response.json()["error"]["code"] == _ALLOWED[body["method"]]
        else:
            assert response.status_code == 403, response.text
            assert response.json()["detail"] == f"Access denied to {action} this agent"


def test_a_v1_a2a_method_needs_the_version_header(
    a2a: TestClient, callers: Callers
) -> None:
    """docs/federation.md: a request without ``A2A-Version`` is v0.3, so a v1
    method name needs ``A2A-Version: 1.0``."""
    headers = _as(callers, MEMBER)
    body = _rpc("GetTask", {"id": "missing"})

    bare = a2a.post(f"/a2a/agents/{ORDERS}", json=body, headers=headers)
    versioned = a2a.post(
        f"/a2a/agents/{ORDERS}", json=body, headers={**headers, "A2A-Version": "1.0"}
    )

    assert bare.status_code == 200
    assert bare.json()["error"]["code"] == -32009  # version not supported
    assert versioned.status_code == 200
    assert versioned.json()["error"]["code"] == -32001  # no such task


def test_a2a_still_needs_a_credential(a2a: TestClient) -> None:
    assert a2a.post(f"/a2a/agents/{ORDERS}", json=_SEND).status_code == 401


# --------------------------------------------------------------------------
# POST /components: agno refuses an id it reserves for its managers
# --------------------------------------------------------------------------


@pytest.mark.parametrize("component_id", ["superagent", "platform-builder-internal"])
@pytest.mark.parametrize("principal", [MEMBER, ADMIN], ids=["member", "admin"])
def test_agno_refuses_a_component_id_it_reserves(
    client: TestClient, callers: Callers, principal: Principal, component_id: str
) -> None:
    """agno 3.2 reserves its manager ids even with the managers off; its
    ``POST /components`` refuses them before storing. Manifest apply writes
    through the database layer instead, so the manifest validator refuses
    them itself."""
    body = {"name": "x", "component_id": component_id, "component_type": "agent"}

    response = client.post("/components", json=body, headers=_as(callers, principal))

    assert (response.status_code, response.json()["detail"]) == (
        409,
        "This component is excluded from the registry",
    )


# --------------------------------------------------------------------------
# External-SDK agents: storable, never run on the host
# --------------------------------------------------------------------------


@pytest.mark.parametrize("sdk", ["claude-agent-sdk", "codex"])
def test_a_stored_external_sdk_agent_does_not_run(
    client: TestClient, callers: Callers, sdk: str
) -> None:
    """agno 3.2 stores an external-SDK agent (``config.sdk``) whose config
    names a working directory, MCP server commands and a permission mode on
    the API host. ixora does not refuse the write; agno refuses to serve one
    without a sandbox unless ``Registry(allow_host_execution=True)``, and
    ixora registers no sandbox and leaves that flag off (the AGNO 3.2 row of
    docs/agent-runtime/DECISIONS.md). Registering either fails here."""
    headers = _as(callers, MEMBER)
    config = {"sdk": sdk, "id": "ext", "name": "ext", "cwd": "/"}
    body = {"name": "ext", "component_id": "ext", "component_type": "agent"}

    created = client.post(
        "/components", json={**body, "config": config}, headers=headers
    )
    assert created.status_code == 201, created.text

    loaded = client.get("/agents/ext", headers=headers)
    assert loaded.status_code == 422
    assert "does not run on its host" in loaded.json()["detail"]
    ran = client.post(
        "/agents/ext/runs", data={"message": "hi", "stream": "false"}, headers=headers
    )
    assert (ran.status_code, ran.json()["detail"]) == (404, "Agent not found")
