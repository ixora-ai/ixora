"""The approval mode (``app._approval_mode``) through each door a run comes
in by, on the app ``app.factory.create_agent_os`` builds in token mode with
Company on, and scripted models. The modes are in memory (the root
``approval_modes`` fixture).

The agent ``ibmi-agent`` has a confirmation-required tool, ``run_sql``.

- Under ``bypass`` it runs without pausing through the REST run route
  (non-streamed and streamed), a queued background run (a member's, and one
  the scheduler fires as a Routine's owner), a team member's run, and a
  child run Ixora Assistant starts with ``run_agent``. The run record carries
  the marker; under ``confirm`` the same runs pause.
- ibmi-team's leader, which holds the IBM i toolkit itself, follows the
  instance default when Ixora Assistant runs the team with ``run_team``.
- Ixora Assistant's own ``continue_paused_run`` and Platform Builder's
  ``archive_component`` keep pausing with the instance default at
  ``bypass``.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from agno.agent import Agent
from agno.os import AgentOS, QueueConfig
from agno.team import Team
from agno.tools import tool
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app._approval_mode  # noqa: F401 — installs the run-time patch
import runtime.models as models_mod
from app._approval_mode import METADATA_KEY
from auth.principals import Principal
from tests.fakes.approvals import FakeApprovals
from tests.http.conftest import INTERNAL_TOKEN, Callers
from tests.http.test_assistant_approvals import _approve_last, _Driven
from tests.http.test_company import COMPANY

MEMBER = Principal(uuid4(), "devuser", "member", False, credential_id=str(uuid4()))
ADMIN = Principal(uuid4(), "admin", "admin", True, credential_id=str(uuid4()))
# A Routine's run as the scheduler fires it: agno's internal token, its owner.
ROUTINE = Principal(ADMIN.id, "admin", "admin", False, via="__scheduler__")
STATEMENT = "SELECT * FROM ACMEDEV.ORDERS"


def _call() -> list[list[tuple[str, dict[str, Any]]]]:
    """One turn calling run_sql (a new list: a scripted model consumes it)."""
    return [[("run_sql", {"statement": STATEMENT})]]


@pytest.fixture(autouse=True)
def no_slots(monkeypatch: pytest.MonkeyPatch) -> None:
    """The run guard finds no profile slots to bind: these agents carry no
    IBM i toolkit."""
    import runtime.guard

    monkeypatch.setattr(
        runtime.guard,
        "get_bindings_service",
        lambda: SimpleNamespace(
            bindings=lambda agent_id, user_id=None: {},
            for_caller=lambda agent_id, principal, user_id=None: None,
        ),
    )


@pytest.fixture
def ran() -> list[str]:
    return []


@pytest.fixture
def run_sql(ran: list[str]) -> Any:
    @tool(requires_confirmation=True)
    def run_sql(statement: str) -> str:
        """Run one SQL statement."""
        ran.append(statement)
        return f"ran: {statement}"

    return run_sql


@pytest.fixture
def child(run_sql: Any) -> Agent:
    return Agent(id="ibmi-agent", name="ibmi-agent", tools=[run_sql])


@pytest.fixture
def app(
    build: Callable[..., FastAPI],
    callers: Callers,
    child: Agent,
    monkeypatch: pytest.MonkeyPatch,
) -> FastAPI:
    monkeypatch.setattr(models_mod, "_followers", [])
    built = build(agents=[child], **COMPANY)
    built.state.internal_service_token = INTERNAL_TOKEN
    return built


def _os(app: FastAPI) -> AgentOS:
    agent_os: AgentOS = app.state.test_agent_os
    return agent_os


def _served(app: FastAPI, agent_id: str = "ibmi-agent") -> Agent:
    [agent] = [a for a in _os(app).agents or [] if a.id == agent_id]
    assert isinstance(agent, Agent)
    return agent


def _run_agent(app: FastAPI, headers: dict[str, str]) -> dict[str, Any]:
    ran = TestClient(app).post(
        "/agents/ibmi-agent/runs",
        data={"message": "go", "stream": "false"},
        headers=headers,
    )
    assert ran.status_code == 200, ran.text
    return ran.json()  # type: ignore[no-any-return]


def _stored_run(
    app: FastAPI, headers: dict[str, str], kind: str, out: dict[str, Any]
) -> dict[str, Any]:
    got = TestClient(app).get(
        f"/{kind}/{out.get('agent_id') or out.get('team_id')}/runs/{out['run_id']}",
        params={"session_id": out["session_id"]},
        headers=headers,
    )
    assert got.status_code == 200, got.text
    return got.json()  # type: ignore[no-any-return]


# --------------------------------------------------------------------------
# REST
# --------------------------------------------------------------------------


def test_a_rest_run_pauses_under_confirm(
    app: FastAPI, callers: Callers, ran: list[str]
) -> None:
    _served(app).model = _Driven(_call())  # type: ignore[arg-type]
    out = _run_agent(app, callers.headers(MEMBER))
    assert out["status"] == "PAUSED"
    assert ran == []
    assert METADATA_KEY not in (out.get("metadata") or {})


def test_a_rest_run_does_not_pause_under_bypass_and_records_it(
    app: FastAPI, callers: Callers, ran: list[str], approval_modes: FakeApprovals
) -> None:
    approval_modes.modes["ibmi-agent"] = "bypass"
    _served(app).model = _Driven(_call())  # type: ignore[arg-type]
    member = callers.headers(MEMBER)

    out = _run_agent(app, member)

    assert out["status"] == "COMPLETED", out
    assert ran == [STATEMENT]
    marker = {"mode": "bypass", "rule": "override", "tools": ["run_sql"]}
    assert out["metadata"][METADATA_KEY] == marker
    stored = _stored_run(app, member, "agents", out)
    assert stored["metadata"][METADATA_KEY] == marker
    [call] = [t for t in stored["tools"] if t["tool_name"] == "run_sql"]
    assert not call.get("requires_confirmation") and call.get("confirmed") is None


def test_a_streamed_run_does_not_pause_under_bypass(
    app: FastAPI, callers: Callers, ran: list[str], approval_modes: FakeApprovals
) -> None:
    approval_modes.stored_default = "bypass"
    _served(app).model = _Driven(_call())  # type: ignore[arg-type]

    response = TestClient(app).post(
        "/agents/ibmi-agent/runs",
        data={"message": "go", "stream": "true"},
        headers=callers.headers(MEMBER),
    )

    assert response.status_code == 200, response.text
    events = [
        json.loads(line.removeprefix("data: "))
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]
    names = [e.get("event") for e in events]
    assert "RunPaused" not in names
    assert "RunCompleted" in names
    assert ran == [STATEMENT]


# --------------------------------------------------------------------------
# Queue and schedules
# --------------------------------------------------------------------------


@pytest.mark.parametrize("caller", [MEMBER, ROUTINE], ids=["member", "routine"])
def test_a_queued_run_does_not_pause_under_bypass(
    build: Callable[..., FastAPI],
    callers: Callers,
    child: Agent,
    ran: list[str],
    approval_modes: FakeApprovals,
    monkeypatch: pytest.MonkeyPatch,
    caller: Principal,
) -> None:
    """A background run runs in agno's queue worker, outside the request, and
    reads the mode when it starts there. The scheduler fires a Routine the
    same way, as its owner, with nobody to answer a pause. The queue runs on
    agno's in-memory store (the durable store needs Postgres)."""
    import app.factory as factory
    from agno.job_queue.store import InMemoryQueueStore

    store = InMemoryQueueStore()
    monkeypatch.setattr(
        factory, "QueueConfig", lambda **kwargs: QueueConfig(**kwargs, db=store)
    )
    monkeypatch.setattr(models_mod, "_followers", [])
    app = build(agents=[child], **{**COMPANY, "scheduler": False})
    app.state.internal_service_token = INTERNAL_TOKEN
    child.model = _Driven(_call())  # type: ignore[assignment]
    approval_modes.modes["ibmi-agent"] = "bypass"
    reader = callers.headers(MEMBER if caller is MEMBER else ADMIN)

    with TestClient(app) as client:
        accepted = client.post(
            "/agents/ibmi-agent/runs",
            data={"message": "go", "stream": "false", "background": "true"},
            headers=callers.headers(caller),
        )
        assert accepted.status_code == 202, accepted.text
        run_id, session_id = accepted.json()["run_id"], accepted.json()["session_id"]
        for _ in range(200):
            got = client.get(
                f"/agents/ibmi-agent/runs/{run_id}",
                params={"session_id": session_id},
                headers=reader,
            )
            if got.status_code == 200 and got.json().get("status") in (
                "COMPLETED",
                "PAUSED",
                "ERROR",
            ):
                break
            time.sleep(0.05)

    assert got.json()["status"] == "COMPLETED", got.text
    assert got.json()["metadata"][METADATA_KEY]["tools"] == ["run_sql"]
    assert ran == [STATEMENT]


# --------------------------------------------------------------------------
# Teams and Ixora Assistant
# --------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["confirm", "bypass"])
def test_a_team_member_follows_its_own_mode(
    build: Callable[..., FastAPI],
    callers: Callers,
    run_sql: Any,
    ran: list[str],
    approval_modes: FakeApprovals,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    monkeypatch.setattr(models_mod, "_followers", [])
    member_agent = Agent(
        id="sql-runner", name="sql-runner", tools=[run_sql], model=_Driven(_call())
    )
    team = Team(
        id="order-desk",
        name="order-desk",
        members=[member_agent],
        model=_Driven(
            [
                [
                    (
                        "delegate_task_to_member",
                        {"member_id": "sql-runner", "task": "read the orders"},
                    )
                ]
            ]
        ),
    )
    app = build(teams=[team], **COMPANY)
    app.state.internal_service_token = INTERNAL_TOKEN
    approval_modes.modes["sql-runner"] = mode  # type: ignore[assignment]

    out = TestClient(app).post(
        "/teams/order-desk/runs",
        data={"message": "go", "stream": "false"},
        headers=callers.headers(MEMBER),
    )

    assert out.status_code == 200, out.text
    if mode == "confirm":
        assert out.json()["status"] == "PAUSED"
        assert ran == []
        return
    assert out.json()["status"] == "COMPLETED", out.text
    assert ran == [STATEMENT]
    # The leader's own run is not marked: its tools follow the instance
    # default, confirm here.
    assert METADATA_KEY not in (out.json().get("metadata") or {})


@pytest.mark.parametrize("default", ["confirm", "bypass"])
def test_ibmi_team_leader_ixora_assistant_runs_follows_the_default(
    build: Callable[..., FastAPI],
    callers: Callers,
    run_sql: Any,
    ran: list[str],
    approval_modes: FakeApprovals,
    monkeypatch: pytest.MonkeyPatch,
    default: str,
) -> None:
    """ibmi-team's leader holds the IBM i toolkit itself. Ixora Assistant
    runs the team with ``run_team``: under an instance default of ``bypass``
    the leader's SQL runs without pausing and Ixora Assistant has no
    ``continue_paused_run`` to ask; under ``confirm`` the team pauses."""
    monkeypatch.setattr(models_mod, "_followers", [])
    team = Team(
        id="ibmi-team",
        name="ibmi-team",
        members=[Agent(id="ibm-i-agent", name="ibm-i-agent")],
        tools=[run_sql],
        model=_Driven(_call()),
    )
    app = build(teams=[team], **COMPANY)
    app.state.internal_service_token = INTERNAL_TOKEN
    approval_modes.stored_default = default  # type: ignore[assignment]
    manager = _os(app)._manager
    assert manager is not None
    manager.team.model = model = _Driven(
        [[("run_team", {"team_id": "ibmi-team", "message": "read the orders"})]]
    )

    out = _chat(app, callers.headers(MEMBER))

    child = model.last("run_team")
    if default == "confirm":
        assert child["status"] == "PAUSED", child
        assert ran == []
        return
    assert out["status"] == "COMPLETED", out
    assert child["status"] == "COMPLETED", child
    assert ran == [STATEMENT]
    [served] = [t for t in _os(app).teams or [] if t.id == "ibmi-team"]
    stored = served.get_run_output(  # type: ignore[union-attr]
        run_id=child["run_id"], session_id=child["session_id"]
    )
    assert stored is not None
    assert stored.metadata[METADATA_KEY] == {
        "mode": "bypass",
        "rule": "default",
        "tools": ["run_sql"],
    }


def _chat(app: FastAPI, headers: dict[str, str]) -> dict[str, Any]:
    ran = TestClient(app).post(
        "/teams/superagent/runs",
        data={"message": "go", "stream": "false"},
        headers=headers,
    )
    assert ran.status_code == 200, ran.text
    return ran.json()  # type: ignore[no-any-return]


def test_a_child_ixora_assistant_starts_does_not_pause_under_bypass(
    app: FastAPI, callers: Callers, ran: list[str], approval_modes: FakeApprovals
) -> None:
    """The case behind the setting: Ixora Assistant runs an IBM i agent, and
    each SQL statement no longer pauses the child and asks for approval."""
    approval_modes.modes["ibmi-agent"] = "bypass"
    manager = _os(app)._manager
    assert manager is not None
    manager.team.model = model = _Driven(
        [[("run_agent", {"agent_id": "ibmi-agent", "message": "read the orders"})]]
    )
    _served(app).model = _Driven(_call())  # type: ignore[arg-type]

    out = _chat(app, callers.headers(MEMBER))

    assert out["status"] == "COMPLETED", out
    child = model.last("run_agent")
    assert child["status"] == "COMPLETED", child
    assert ran == [STATEMENT]
    stored = _served(app).get_run_output(
        run_id=child["run_id"], session_id=child["session_id"]
    )
    assert stored is not None and stored.metadata[METADATA_KEY]["tools"] == ["run_sql"]


def test_ixora_assistants_continue_paused_run_still_pauses(
    app: FastAPI, callers: Callers, ran: list[str], approval_modes: FakeApprovals
) -> None:
    """With the instance default at bypass and the child kept at confirm,
    the child pauses and Ixora Assistant's own continue_paused_run still
    waits for the person."""
    approval_modes.stored_default = "bypass"
    approval_modes.modes["ibmi-agent"] = "confirm"
    manager = _os(app)._manager
    assert manager is not None
    manager.team.model = _Driven(
        [
            [("run_agent", {"agent_id": "ibmi-agent", "message": "read"})],
            _approve_last("run_agent"),
        ]
    )
    _served(app).model = _Driven(_call())  # type: ignore[arg-type]

    out = _chat(app, callers.headers(MEMBER))

    assert out["status"] == "PAUSED", out
    [requirement] = [r for r in out["requirements"] if r.get("confirmation") is None]
    assert requirement["tool_execution"]["tool_name"] == "continue_paused_run"
    assert ran == []


def test_platform_builders_confirmations_still_pause(
    app: FastAPI, callers: Callers, approval_modes: FakeApprovals
) -> None:
    approval_modes.stored_default = "bypass"
    manager = _os(app)._manager
    assert manager is not None
    manager.team.model = _Driven(
        [
            [
                (
                    "delegate_task_to_member",
                    {"member_id": "platform-builder", "task": "archive it"},
                )
            ]
        ]
    )
    manager.builder.model = _Driven(
        [[("archive_component", {"component_id": "order-holds"})]]
    )

    out = _chat(app, callers.headers(ADMIN))

    assert out["status"] == "PAUSED", out
    [requirement] = [r for r in out["requirements"] if r.get("confirmation") is None]
    assert requirement["tool_execution"]["tool_name"] == "archive_component"
    assert "platform-builder" not in approval_modes.reads
