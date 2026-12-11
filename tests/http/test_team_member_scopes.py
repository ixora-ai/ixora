"""HTTP-tier tests for the run guard's per-member check of a stored team.

A run or a continue of a stored team needs, besides the team's run scope,
``agents:<id>:run`` for every stored agent the team runs (403
``member_run_denied``), checked against the scopes the caller acts with: a
person's role, a service account's stored scopes, and a scheduled run's
owner. Requests pass through agno's real ``AuthMiddleware`` and ixora's caller
middleware (the ``callers`` fixture) to the run guard and a stand-in run
route; agno's component store is the in-memory store of
``tests/http/test_team_manifest.py``.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import db.session
import runtime.agents as agents_mod
import runtime.guard as guard_mod
from auth.principals import SCHEDULER_PRINCIPAL, Principal
from runtime.guard import RunGuardMiddleware
from tests.http.conftest import Callers
from tests.http.test_team_manifest import _Store

TEAM = "shop-team"
FLOW = "shop-flow"
SALES, SUPPORT = "postgres-sales", "mysql-support"


def _member(agent_id: str) -> dict[str, Any]:
    """An ixora/v3 member with no sources: nothing starts for it."""
    return {
        "id": agent_id,
        "name": agent_id,
        "metadata": {"ixora": {"managed_by": "manifest", "manifest": "ixora/v3"}},
        "dependencies": {"sources": {}},
    }


def _team(team_id: str, members: list[str]) -> dict[str, Any]:
    return {
        "id": team_id,
        "name": team_id,
        "members": [{"type": "agent", "agent_id": m} for m in members],
        "metadata": {"ixora": {"managed_by": "manifest", "kind": "Team"}},
    }


def _links(members: list[str]) -> list[dict[str, Any]]:
    return [
        {"link_kind": "member", "child_component_id": m, "child_version": 1}
        for m in members
    ]


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> _Store:
    found = _Store()
    for agent_id in (SALES, SUPPORT):
        found.put(agent_id, "agent", _member(agent_id), owner="alice")
    found.put(
        TEAM,
        "team",
        _team(TEAM, [SALES, SUPPORT]),
        owner="alice",
        links=_links([SALES, SUPPORT]),
    )
    found.put(FLOW, "workflow", {"id": FLOW, "name": FLOW, "steps": []}, owner="alice")
    for module in (guard_mod, agents_mod, db.session):
        monkeypatch.setattr(module, "get_postgres_db", lambda: found)
    return found


@pytest.fixture
def client(store: _Store, callers: Callers) -> TestClient:
    app = FastAPI()

    @app.post("/teams/{team_id}/runs")
    def run(team_id: str) -> dict[str, str]:
        return {"ran": team_id}

    @app.post("/teams/{team_id}/runs/{run_id}/continue")
    def resume(team_id: str, run_id: str) -> dict[str, str]:
        return {"continued": run_id}

    @app.post("/agents/{agent_id}/runs")
    def run_agent(agent_id: str) -> dict[str, str]:
        return {"ran": agent_id}

    @app.post("/workflows/{workflow_id}/runs")
    def run_workflow(workflow_id: str) -> dict[str, Any]:
        from auth.caller import run_scopes

        return {"ran": workflow_id, "scopes": run_scopes()}

    @app.post("/company/tasks/{task_id}/runs")
    def run_task(task_id: str) -> dict[str, str]:
        return {"ran": task_id}

    @app.get("/schedules")
    def schedules() -> list[str]:
        return []

    app.add_middleware(RunGuardMiddleware)
    return TestClient(callers.app(app))


def _runner(roles: Any, scopes: list[str]) -> Principal:
    """A person whose role ``runner`` holds ``scopes``."""
    roles.set_role_scopes("role:runner", scopes, name="runner")
    return Principal(uuid4(), "devuser", "runner", False, credential_id=str(uuid4()))


ONE_MEMBER = ["teams:run", "teams:superagent:run", f"agents:{SALES}:run"]
BOTH_MEMBERS = [*ONE_MEMBER, f"agents:{SUPPORT}:run"]


def _post(client: TestClient, callers: Callers, principal: Principal, path: str) -> Any:
    return client.post(
        path, data={"message": "hi"}, headers=callers.headers(principal, None)
    )


def test_a_caller_who_may_not_run_a_member_may_not_run_the_team(
    client, callers, roles
) -> None:
    runner = _runner(roles, ONE_MEMBER)
    for path in (f"/teams/{TEAM}/runs", f"/teams/{TEAM}/runs/r1/continue"):
        resp = _post(client, callers, runner, path)
        assert resp.status_code == 403, resp.text
        body = resp.json()
        assert (body["error_id"], body["agent"]) == ("member_run_denied", SUPPORT)
        assert body["detail"] == (
            f"Team {TEAM} runs agent {SUPPORT}, which you may not run: running "
            f"the team needs agents:{SUPPORT}:run as well as the team's run scope."
        )


def test_a_caller_who_may_run_every_member_runs_the_team(
    client, callers, roles
) -> None:
    runner = _runner(roles, BOTH_MEMBERS)
    assert _post(client, callers, runner, f"/teams/{TEAM}/runs").json() == {"ran": TEAM}
    resp = _post(client, callers, runner, f"/teams/{TEAM}/runs/r1/continue")
    assert resp.json() == {"continued": "r1"}


def test_a_nested_teams_members_count(client, callers, roles, store) -> None:
    store.put(
        "outer-team",
        "team",
        {"id": "outer-team", "members": [{"type": "team", "team_id": TEAM}]},
        owner="alice",
        links=[{"link_kind": "member", "child_component_id": TEAM, "child_version": 1}],
    )
    runner = _runner(roles, ONE_MEMBER)
    resp = _post(client, callers, runner, "/teams/outer-team/runs")
    assert (resp.status_code, resp.json()["agent"]) == (403, SUPPORT)


def test_the_scopes_of_a_service_account_and_an_admin(client, callers) -> None:
    account = Principal(
        uuid4(), "devuser", "member", False, via="sa:ci", credential_id=str(uuid4())
    )
    headers = callers.headers(account, ONE_MEMBER)
    resp = client.post(f"/teams/{TEAM}/runs", data={"message": "x"}, headers=headers)
    assert (resp.status_code, resp.json()["error_id"]) == (403, "member_run_denied")

    admin = Principal(uuid4(), "admin", "admin", True, credential_id=str(uuid4()))
    assert _post(client, callers, admin, f"/teams/{TEAM}/runs").status_code == 200


def test_a_scheduled_run_is_checked_against_its_owner(client, callers, roles) -> None:
    """The scheduler's own token holds ``agents:run``; the run acts with the
    schedule owner's scopes."""
    roles.set_role_scopes("role:runner", ONE_MEMBER, name="runner")
    owner = Principal(uuid4(), "devuser", "runner", False, via="__scheduler__")
    resp = _post(client, callers, owner, f"/teams/{TEAM}/runs")
    assert (resp.status_code, resp.json()["error_id"]) == (403, "member_run_denied")

    roles.set_role_scopes("role:runner", BOTH_MEMBERS, name="runner")
    assert _post(client, callers, owner, f"/teams/{TEAM}/runs").status_code == 200


OWNER_REQUIRED = (
    "This run has no owner: a schedule or task must belong to a user or service "
    "account to run an agent, team or workflow."
)


def test_an_unowned_request_may_not_run_a_stored_agent_team_or_task(
    client, callers
) -> None:
    """agno's internal token with no owner (a schedule that belongs to
    nobody) runs or continues no stored agent, team or workflow, and starts
    no Company Task run."""
    for path in (
        f"/teams/{TEAM}/runs",
        f"/teams/{TEAM}/runs/r1/continue",
        f"/agents/{SALES}/runs",
        f"/workflows/{FLOW}/runs",
        f"/workflows/{FLOW}/runs/r1/continue",
    ):
        resp = _post(client, callers, SCHEDULER_PRINCIPAL, path)
        assert resp.status_code == 403, path
        assert resp.json() == {
            "detail": OWNER_REQUIRED,
            "error_id": "run_owner_required",
        }
    # Outside agno's Company tick the internal token holds no tasks:write.
    resp = _post(client, callers, SCHEDULER_PRINCIPAL, "/company/tasks/t1/runs")
    assert resp.status_code == 403


async def test_the_company_tick_may_not_start_a_task_nobody_accepted(
    client, callers
) -> None:
    """agno's Company tick starts an accepted Task's run over its internal
    token, with tasks:write and the person who accepted it as the owner. A
    Task with no acceptor has no owner, so its run is refused."""
    import httpx
    from agno.company.execution import _automatic_task

    token = _automatic_task.set({"id": "t1"})
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=client.app), base_url="http://test"
        ) as tick:
            resp = await tick.post(
                "/company/tasks/t1/runs",
                json={"attempt": 1},
                headers=callers.headers(SCHEDULER_PRINCIPAL, None),
            )
    finally:
        _automatic_task.reset(token)
    assert resp.status_code == 403, resp.text
    assert resp.json()["error_id"] == "run_owner_required"


def test_an_unowned_request_that_runs_nothing_stored_passes(client, callers) -> None:
    """The automation tick and agno's other internal calls keep working, and
    so does a run of something with no stored row (agno answers it)."""
    headers = callers.headers(SCHEDULER_PRINCIPAL, None)
    assert client.get("/schedules", headers=headers).status_code == 200
    resp = _post(client, callers, SCHEDULER_PRINCIPAL, "/teams/no-such-team/runs")
    assert resp.status_code == 200, resp.text


def test_an_unowned_request_acts_with_no_scopes(client, callers) -> None:
    """Its token's scopes pass agno's gate, but a run it starts acts for
    nobody: the per-member check sees no scopes, so a stored agent reached
    through something not stored (agno's background fallback copies the
    request's context into the run) is refused."""
    resp = _post(client, callers, SCHEDULER_PRINCIPAL, "/workflows/no-such-flow/runs")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"ran": "no-such-flow", "scopes": []}


def test_the_manager_team_is_not_checked(client, callers, roles) -> None:
    """agno's manager team (Ixora Assistant) has no stored row: the team's
    run scope is all it needs."""
    runner = _runner(roles, [*ONE_MEMBER, "teams:superagent:run"])
    resp = _post(client, callers, runner, "/teams/superagent/runs")
    assert resp.status_code == 200, resp.text


def test_a_code_defined_team_is_not_judged_by_a_stored_row_with_its_id(
    client, callers, roles, store, monkeypatch: pytest.MonkeyPatch
) -> None:
    """agno serves a code-defined team ahead of a stored row with its id, so
    a row someone stored under that id neither refuses the team's runs for
    members it names nor runs."""
    from agno.team import Team

    monkeypatch.setattr(agents_mod, "_code_components", {})
    agents_mod.register_code_components([], [Team(id="ops-team", members=[])], [])
    store.put("ops-team", "team", _team("ops-team", [SUPPORT]), links=_links([SUPPORT]))
    runner = _runner(roles, [*ONE_MEMBER, "teams:ops-team:run"])
    resp = _post(client, callers, runner, "/teams/ops-team/runs")
    assert resp.status_code == 200, resp.text


def test_a_code_defined_team_is_judged_by_its_own_tools(
    client, callers, roles, store, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The conversion check judges the code-defined team agno serves, not a
    stored row with its id: a row carrying the IBM i toolkit under the id of
    a code team without it runs, and a code team whose own tools include
    IBMiToolkit is refused up front."""
    from agno.team import Team

    from agents.tools.ibmi import IBMiToolkit

    monkeypatch.setattr(agents_mod, "_code_components", {})
    agents_mod.register_code_components(
        [],
        [
            Team(id="ops-team", members=[]),
            Team(id="ibmi-ops", members=[], tools=[IBMiToolkit()]),
        ],
        [],
    )
    row = {**_team("ops-team", []), "tools": [{"name": "run_sql", "toolkit": "ibmi"}]}
    store.put("ops-team", "team", row)
    runner = _runner(roles, ["teams:run"])
    resp = _post(client, callers, runner, "/teams/ops-team/runs")
    assert resp.status_code == 200, resp.text

    resp = _post(client, callers, runner, "/teams/ibmi-ops/runs")
    assert resp.status_code == 409, resp.text
    assert (resp.json()["error_id"], resp.json()["agent"]) == (
        "agent_needs_conversion",
        "ibmi-ops",
    )


def test_a_stored_team_under_a_nested_code_teams_id_is_checked(
    client, callers, roles, store, monkeypatch: pytest.MonkeyPatch
) -> None:
    """agno serves only the deployment's top-level teams ahead of a stored
    row, so a code team nested in another does not exempt a stored team that
    took its id: agno loads that team from the store."""
    from agno.team import Team

    monkeypatch.setattr(agents_mod, "_code_components", {})
    nested = Team(id="ops-sub", members=[])
    agents_mod.register_code_components([], [Team(id="ops-team", members=[nested])], [])
    store.put("ops-sub", "team", _team("ops-sub", [SUPPORT]), links=_links([SUPPORT]))
    runner = _runner(roles, [*ONE_MEMBER, "teams:ops-sub:run"])
    resp = _post(client, callers, runner, "/teams/ops-sub/runs")
    assert resp.status_code == 403, resp.text
    assert resp.json()["error_id"] == "member_run_denied"


def test_a_code_team_whose_member_carries_ibmi_is_refused(
    client, callers, roles, store, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A code-defined team is judged by the tools of the agents it runs as
    well as its own: a member with IBMiToolkit has no connection either."""
    from agno.agent import Agent
    from agno.team import Team

    from agents.tools.ibmi import IBMiToolkit

    monkeypatch.setattr(agents_mod, "_code_components", {})
    member = Agent(id="ibmi-member", tools=[IBMiToolkit()])
    agents_mod.register_code_components([], [Team(id="ibmi-ops", members=[member])], [])
    runner = _runner(roles, ["teams:run"])
    resp = _post(client, callers, runner, "/teams/ibmi-ops/runs")
    assert resp.status_code == 409, resp.text
    assert (resp.json()["error_id"], resp.json()["agent"]) == (
        "agent_needs_conversion",
        "ibmi-ops",
    )


def test_a_stored_team_under_a_code_agents_id_is_checked(
    client, callers, roles, store, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A code-defined agent's id does not exempt a stored team that took it:
    agno loads that team from the store."""
    from agno.agent import Agent

    monkeypatch.setattr(agents_mod, "_code_components", {})
    agents_mod.register_code_components([Agent(id="ops-agent")], [], [])
    store.put(
        "ops-agent", "team", _team("ops-agent", [SUPPORT]), links=_links([SUPPORT])
    )
    runner = _runner(roles, [*ONE_MEMBER, "teams:ops-agent:run"])
    resp = _post(client, callers, runner, "/teams/ops-agent/runs")
    assert resp.status_code == 403, resp.text
    assert resp.json()["error_id"] == "member_run_denied"


def test_a_team_the_caller_may_not_see_is_left_to_agno(
    client, callers, roles, store
) -> None:
    store.components[TEAM]["private"] = True
    store.components[TEAM]["user_id"] = "bob"
    runner = _runner(roles, ONE_MEMBER)
    assert _post(client, callers, runner, f"/teams/{TEAM}/runs").status_code == 200


def test_a_pinned_run_checks_the_version_it_loads(
    client, callers, roles, store
) -> None:
    """Version 2 drops the member the caller may not run; a run pinned to
    version 1 still runs it."""
    store.put(TEAM, "team", _team(TEAM, [SALES]), owner="alice", links=_links([SALES]))
    runner = _runner(roles, ONE_MEMBER)
    assert _post(client, callers, runner, f"/teams/{TEAM}/runs").status_code == 200
    resp = client.post(
        f"/teams/{TEAM}/runs",
        data={"message": "hi", "version": "1"},
        headers=callers.headers(runner, None),
    )
    assert (resp.status_code, resp.json()["agent"]) == (403, SUPPORT)
