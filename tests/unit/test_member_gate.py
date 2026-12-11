"""The run guard's member check at the start of every team and workflow run
(:func:`runtime.guard.run_member_refusal`), and the scopes it reads
(:func:`auth.caller.run_scopes`).

agno's REST routes, its ``/mcp`` run tools, A2A, Ixora Assistant's
``run_team``, the durable queue worker (background runs, schedules, Company
Tasks) and a workflow step all run a team through ``Team.arun`` / ``run`` or
continue it through ``acontinue_run``; these tests drive those entry points
on real agno objects, with a model that answers without calling a tool."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from agno.agent import Agent
from agno.models.base import Model
from agno.models.response import ModelResponse
from agno.run.authorization import RunAuthorization, authorization_scope
from agno.run.base import RunStatus
from agno.team import Team
from agno.workflow import Step, Workflow

import auth.caller as caller_mod
from app.errors import ApiError
from auth.context import acting_scopes, interface_run
from auth.principals import Principal
from runtime.agents import SURFACE_KEY
from runtime.guard import run_member_refusal

SALES, SUPPORT = "postgres-sales", "mysql-support"
ONE = ["teams:run", f"agents:{SALES}:run"]
BOTH = [*ONE, f"agents:{SUPPORT}:run"]


class _Done(Model):
    """Answers ``DONE`` without calling a tool."""

    def __init__(self) -> None:
        super().__init__(id="done", name="Done", provider="Done")

    def invoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
        return ModelResponse(role="assistant", content="DONE")

    async def ainvoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
        return ModelResponse(role="assistant", content="DONE")

    def invoke_stream(self, *args: Any, **kwargs: Any) -> Iterator[ModelResponse]:
        yield ModelResponse(role="assistant", content="DONE")

    async def ainvoke_stream(
        self, *args: Any, **kwargs: Any
    ) -> AsyncIterator[ModelResponse]:
        yield ModelResponse(role="assistant", content="DONE")

    def _parse_provider_response(self, response: Any, **kwargs: Any) -> ModelResponse:
        return response  # type: ignore[no-any-return]

    def _parse_provider_response_delta(self, response: Any) -> ModelResponse:
        return response  # type: ignore[no-any-return]


def _stored(agent_id: str) -> Agent:
    """A member as agno loads it from the store (the load hook marks it)."""
    return Agent(
        id=agent_id,
        model=_Done(),
        dependencies={SURFACE_KEY: {}},
        telemetry=False,
    )


def _team(*members: Any, team_id: str = "shop-team") -> Team:
    return Team(id=team_id, members=list(members), model=_Done(), telemetry=False)


@pytest.fixture
def scopes() -> Iterator[Any]:
    """Run as a request whose caller acts with the scopes set here."""

    yield acting_scopes.set
    acting_scopes.set(None)  # an async test sets it in its own context


def _refused(exc: pytest.ExceptionInfo[ApiError], agent_id: str) -> None:
    assert exc.value.status_code == 403
    assert exc.value.error_id == "member_run_denied"
    assert exc.value.extra == {"agent": agent_id}


async def test_a_team_run_is_refused_unless_the_caller_may_run_every_member(
    scopes: Any,
) -> None:
    team = _team(_stored(SALES), _stored(SUPPORT))
    scopes(ONE)
    with pytest.raises(ApiError) as exc:
        await team.arun("hi")
    _refused(exc, SUPPORT)
    assert exc.value.detail == (
        f"Team shop-team runs agent {SUPPORT}, which you may not run: running "
        f"the team needs agents:{SUPPORT}:run as well as the team's run scope."
    )
    with pytest.raises(ApiError):
        team.arun("hi", stream=True)  # refused before agno streams anything
    with pytest.raises(ApiError):
        team.run("hi")

    scopes(BOTH)
    assert (await team.arun("hi")).status == RunStatus.completed


async def test_a_continue_is_checked_too(scopes: Any) -> None:
    team = _team(_stored(SALES), _stored(SUPPORT))
    scopes(ONE)
    with pytest.raises(ApiError) as exc:
        await team.acontinue_run(run_id="r1", session_id="s1")
    _refused(exc, SUPPORT)
    with pytest.raises(ApiError):
        team.continue_run(run_id="r1", session_id="s1")


async def test_nested_teams_and_workflow_steps_count(scopes: Any) -> None:
    scopes(ONE)
    outer = _team(_stored(SALES), _team(_stored(SUPPORT), team_id="inner"))
    with pytest.raises(ApiError) as exc:
        await outer.arun("hi")
    _refused(exc, SUPPORT)

    flow = Workflow(
        id="shop-flow",
        steps=[Step(name="sales", agent=_stored(SALES)), _stored(SUPPORT)],
    )
    with pytest.raises(ApiError) as exc:
        await flow.arun("hi")
    _refused(exc, SUPPORT)
    assert str(exc.value.detail).startswith("Workflow shop-flow runs agent")


async def test_code_members_and_teams_without_stored_members_are_not_checked(
    scopes: Any,
) -> None:
    """Only agents agno loaded from the store are checked: a code member, or
    a team such as Ixora Assistant that runs no stored agent, needs no member
    scope and no caller scopes at all."""
    scopes(None)
    code = Agent(id="code-member", model=_Done(), telemetry=False)
    assert (await _team(code).arun("hi")).status == RunStatus.completed


async def test_building_a_team_is_never_refused(scopes: Any) -> None:
    """Only agno's run and continue entry points are checked. Initialising,
    copying and serialising a team with a stored member (what a load for
    inspect, apply or boot does after ``Team.from_dict``) pass with no member
    scope at all."""
    scopes([])
    team = _team(_stored(SUPPORT))
    team.initialize_team()
    copy = team.deep_copy()
    copy.initialize_team()
    assert copy.to_dict()["members"] == [{"type": "agent", "agent_id": SUPPORT}]
    with pytest.raises(ApiError):  # while a run of the same team is refused
        await copy.arun("hi")


async def test_a_run_with_no_caller_scopes_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Outside a request, with no authority naming a caller (an ownerless
    run), the scopes cannot be found and the run is refused."""
    monkeypatch.setattr(caller_mod.settings.auth, "mode", "token", raising=False)
    team = _team(_stored(SALES))
    assert acting_scopes.get() is None
    with pytest.raises(ApiError) as exc:
        await team.arun("hi")
    _refused(exc, SALES)


def _authority(principal_id: str | None, **kwargs: Any) -> RunAuthorization:
    from agno.os.authz.provider import AuthorizationContext

    return RunAuthorization(
        provider=None,  # type: ignore[arg-type]
        context=AuthorizationContext(principal_id=principal_id, scopes=["agents:run"]),
        **kwargs,
    )


@pytest.fixture
def principals(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """devuser holds role ``runner`` (``ONE``); the account ``sa:ci`` stores
    ``BOTH``."""
    people = {"devuser": Principal(SimpleNamespace(), "devuser", "runner", False)}
    accounts = {
        "ci": SimpleNamespace(
            expired=lambda: False,
            owner_id="u1",
            owner_name="devuser",
            role="runner",
            account_role=None,
            disabled_at=None,
            scopes=list(BOTH),
        )
    }
    service = SimpleNamespace(get=people.get, service_account_owner=accounts.get)
    monkeypatch.setattr(caller_mod, "get_principal_service", lambda: service)
    monkeypatch.setattr(
        caller_mod,
        "role_scopes",
        lambda role: [*BOTH, "agents:run"] if role == "runner-wide" else list(ONE),
    )
    monkeypatch.setattr(caller_mod, "missing", lambda bound, scopes: [])
    monkeypatch.setattr(caller_mod.settings.auth, "mode", "token", raising=False)
    return {"people": people, "accounts": accounts}


def test_outside_a_request_the_scopes_are_those_of_the_authoritys_caller(
    principals: dict[str, Any],
) -> None:
    """In agno's queue worker (a background run, a schedule's or a Task's
    saved authority) the scopes are worked out now, as the caller middleware
    works them out: a person's role scopes, an account's stored scopes. The
    authority's own scopes (here ``agents:run``) are never used."""
    team = _team(_stored(SALES), _stored(SUPPORT))
    with authorization_scope(lambda: _authority("devuser", scheduled=True)):
        assert caller_mod.run_scopes() == ONE
        assert run_member_refusal(team) is not None
    with authorization_scope(lambda: _authority("sa:ci", saved=True)):
        assert caller_mod.run_scopes() == BOTH
        assert run_member_refusal(team) is None
    for nobody in (None, "", "__scheduler__", "gone", "sa:gone"):
        with authorization_scope(lambda nobody=nobody: _authority(nobody)):
            assert caller_mod.run_scopes() is None
            assert run_member_refusal(team) is not None


def test_a_company_tasks_authority_names_its_caller(
    principals: dict[str, Any],
) -> None:
    from agno.company.execution import _ExecutorAuthorization

    executor = _ExecutorAuthorization(_authority("sa:ci", saved=True), task_id="t1")
    with authorization_scope(lambda: executor):
        assert caller_mod.run_scopes() == BOTH


def test_a_disabled_or_overreaching_account_has_no_scopes(
    principals: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    principals["accounts"]["ci"].disabled_at = 1
    with authorization_scope(lambda: _authority("sa:ci")):
        assert caller_mod.run_scopes() is None
    principals["accounts"]["ci"].disabled_at = None
    monkeypatch.setattr(caller_mod, "missing", lambda bound, scopes: ["x"])
    with authorization_scope(lambda: _authority("sa:ci")):
        assert caller_mod.run_scopes() is None


def test_a_request_s_scopes_win_and_a_chat_interface_run_has_none(
    principals: dict[str, Any], scopes: Any
) -> None:
    scopes(["teams:run"])
    with authorization_scope(lambda: _authority("sa:ci")):
        assert caller_mod.run_scopes() == ["teams:run"]
    scopes(None)
    token = interface_run.set("slack")
    try:
        with authorization_scope(lambda: _authority("devuser")):
            assert caller_mod.run_scopes() is None
    finally:
        interface_run.reset(token)


def test_without_sign_in_every_run_is_the_local_admins(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(caller_mod.settings.auth, "mode", "none", raising=False)
    assert caller_mod.run_scopes() == ["agent_os:admin"]
    assert run_member_refusal(_team(_stored(SUPPORT))) is None
