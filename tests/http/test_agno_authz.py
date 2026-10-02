"""What agno 3.1's authorization does to ixora's callers, on the real app.

The app is the one ``app.factory.create_agent_os`` builds in token mode (two
code agents, agno's role store with the shipped roles, on a SQLite database),
called with real access JWTs and service-account tokens. agno enforces these
rules itself; the tests pin that the roles and service-account scopes ixora
hands out meet them:

- a member's token carries no scopes: agno decides by their role, and agno's
  gates that read ``request.state.scopes`` see the role's;
- agno's ``/authz`` role API is mounted, admin-only to read, refused to write;
- ``/filesystem/*`` needs ``filesystem:read``, which no member holds;
- an eval needs ``run`` on its target agent or team, besides ``evals:write``;
- ``GET /config`` lists only the agents the caller may read.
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
    monkeypatch.setattr(runtime.guard, "_schedule_refusal", lambda body, _id: None)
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
# /filesystem: members get 403, admins an empty listing
# --------------------------------------------------------------------------


def test_a_member_is_refused_the_filesystem(
    client: TestClient, callers: Callers
) -> None:
    """No agent holds a filesystem (stored ones are refused), so no role
    grants ``filesystem:read``."""
    response = client.get("/filesystem/files", headers=_as(callers, MEMBER))

    assert response.status_code == 403


def test_an_admin_lists_no_files(client: TestClient, callers: Callers) -> None:
    response = client.get("/filesystem/files", headers=_as(callers, ADMIN))

    assert response.status_code == 200
    assert response.json()["entries"] == []
    assert response.json()["meta"]["total_count"] == 0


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
