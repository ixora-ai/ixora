"""Approving, from Ixora Assistant's chat, a run it started that paused
(``app.assistant_approvals``), on the app ``app.factory.create_agent_os``
builds in token mode with Company on, and scripted models.

The child agent ``ibmi-agent`` has a confirmation-required tool. Ixora
Assistant runs it with ``run_agent``, which returns ``PAUSED``; Ixora
Assistant then calls ``continue_paused_run``, so its own run pauses with the
child's pending call in that call's arguments, and the person approves it
through the team's continue route.

- Approving continues the child: its call runs, and the tool result carries
  the child's output. A child that pauses twice needs two approvals.
- Arguments that differ from the pending call continue nothing.
- A run that is not paused, a missing run, and another caller's run are
  refused, and nothing runs.
- Rejecting leaves the child's call rejected, with the person's note, through
  ``reject_paused_run``.
- The same holds for a streamed run of Ixora Assistant, a queued background
  run (in agno's worker), and a team child paused on its member's call.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import pytest
from agno.agent import Agent
from agno.os import AgentOS, QueueConfig
from agno.run.base import RunStatus
from agno.team import Team
from agno.tools import tool
from fastapi import FastAPI
from fastapi.testclient import TestClient

import runtime.models as models_mod
from app.assistant_approvals import _NOT_HERE, REJECTED
from auth.principals import Principal
from tests.http.conftest import INTERNAL_TOKEN, Callers
from tests.http.test_company import COMPANY, _Scripted

MEMBER = Principal(uuid4(), "devuser", "member", False, credential_id=str(uuid4()))
ADMIN = Principal(uuid4(), "admin", "admin", True, credential_id=str(uuid4()))
DELETE = "DELETE FROM ACMEDEV.ORDERS WHERE STATUS = 'X'"
UPDATE = "UPDATE ACMEDEV.ORDERS SET STATUS = 'Y'"

Call = tuple[str, dict[str, Any]]
Turn = list[Call] | Callable[["_Driven"], list[Call]]


class _Driven(_Scripted):
    """``_Scripted`` whose turns may be built from the tool results it has
    seen so far: a callable turn gets the model and returns the calls."""

    def __init__(self, script: list[Turn]) -> None:
        super().__init__(script)  # type: ignore[arg-type]

    system: str = ""

    def _next(self, messages: Any) -> Any:
        for message in messages or []:
            if getattr(message, "role", None) == "system":
                self.system = str(message.content)
            if getattr(message, "role", None) == "tool":
                seen = (message.tool_name, str(message.content))
                if seen not in self.results:
                    self.results.append(seen)
        if self.script and callable(self.script[0]):
            self.script[0] = self.script[0](self)  # type: ignore[operator]
        return super()._next(messages)

    def last(self, tool_name: str) -> dict[str, Any]:
        """The last result of ``tool_name`` this model was shown, as JSON."""
        [*_, (_, content)] = [r for r in self.results if r[0] == tool_name]
        return json.loads(content)  # type: ignore[no-any-return]


def _approve(payload: dict[str, Any], **changes: Any) -> Call:
    """The ``continue_paused_run`` call for a ``PAUSED`` runner result."""
    kind = "team" if "team_id" in payload else "agent"
    args = {
        "run_id": payload["run_id"],
        "session_id": payload["session_id"],
        "component_type": kind,
        "component_id": payload[f"{kind}_id"],
        "calls": [
            {
                "tool_name": r["tool_execution"]["tool_name"],
                "tool_args": r["tool_execution"]["tool_args"],
            }
            for r in payload["requirements"]
        ],
    }
    return ("continue_paused_run", {**args, **changes})


def _approve_last(tool_name: str, **changes: Any) -> Callable[[_Driven], list[Call]]:
    return lambda model: [_approve(model.last(tool_name), **changes)]


RUN_CHILD: list[Call] = [
    ("run_agent", {"agent_id": "ibmi-agent", "message": "clean up the orders"})
]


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


def _script(app: FastAPI, assistant: list[Turn], child: list[Turn]) -> _Driven:
    """Give Ixora Assistant and the child agent their scripts; returns
    Ixora Assistant's model."""
    agent_os = _os(app)
    assert agent_os._manager is not None
    agent_os._manager.team.model = model = _Driven(assistant)
    [served] = [a for a in agent_os.agents or [] if a.id == "ibmi-agent"]
    served.model = _Driven(child)  # type: ignore[union-attr]
    return model


def _run(
    app: FastAPI, headers: dict[str, str], session_id: str | None = None
) -> dict[str, Any]:
    form = {"message": "go", "stream": "false"}
    if session_id:
        form["session_id"] = session_id
    ran = TestClient(app).post("/teams/superagent/runs", data=form, headers=headers)
    assert ran.status_code == 200, ran.text
    return ran.json()  # type: ignore[no-any-return]


def _unresolved(paused: dict[str, Any]) -> list[dict[str, Any]]:
    """The requirements of a paused run's result that are not answered yet
    (the result lists the answered ones of earlier pauses too)."""
    return [r for r in paused["requirements"] if r.get("confirmation") is None]


def _decide(
    app: FastAPI,
    headers: dict[str, str],
    paused: dict[str, Any],
    confirmed: bool,
    note: str | None = None,
) -> dict[str, Any]:
    """Answer Ixora Assistant's paused run as a client does."""
    requirements = []
    for requirement in _unresolved(paused):
        requirement = {**requirement, "confirmation": confirmed}
        if note is not None:
            requirement["confirmation_note"] = note
        requirements.append(requirement)
    response = TestClient(app).post(
        f"/teams/superagent/runs/{paused['run_id']}/continue",
        data={
            "requirements": json.dumps(requirements),
            "session_id": paused["session_id"],
            "stream": "false",
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


def _pending_call(paused: dict[str, Any]) -> dict[str, Any]:
    """The arguments of the one call Ixora Assistant's paused run waits on."""
    assert paused["status"] == "PAUSED", paused
    [requirement] = _unresolved(paused)
    execution = requirement["tool_execution"]
    assert execution["tool_name"] == "continue_paused_run"
    return execution["tool_args"]  # type: ignore[no-any-return]


def _child_run(app: FastAPI, payload: dict[str, Any]) -> Any:
    [served] = [a for a in _os(app).agents or [] if a.id == "ibmi-agent"]
    return served.get_run_output(  # type: ignore[union-attr]
        run_id=payload["run_id"], session_id=payload["session_id"]
    )


# --------------------------------------------------------------------------
# Approve
# --------------------------------------------------------------------------


def test_approving_continues_the_child_and_returns_its_output(
    app: FastAPI, callers: Callers, ran: list[str]
) -> None:
    member = callers.headers(MEMBER)
    model = _script(
        app,
        assistant=[RUN_CHILD, _approve_last("run_agent")],
        child=[[("run_sql", {"statement": DELETE})]],
    )

    paused = _run(app, member)

    # Ixora Assistant's own run waits on continue_paused_run, whose arguments
    # show the child's pending call.
    args = _pending_call(paused)
    assert args["component_id"] == "ibmi-agent"
    assert args["calls"] == [
        {"tool_name": "run_sql", "tool_args": {"statement": DELETE}}
    ]
    child = model.last("run_agent")
    assert child["status"] == "PAUSED" and ran == []

    done = _decide(app, member, paused, confirmed=True)

    assert done["status"] == "COMPLETED", done
    assert ran == [DELETE]
    result = model.last("continue_paused_run")
    assert (result["status"], result["content"]) == ("COMPLETED", "DONE")
    assert result["run_id"] == child["run_id"]
    assert _child_run(app, child).status == RunStatus.completed


def test_a_child_that_pauses_twice_needs_two_approvals(
    app: FastAPI, callers: Callers, ran: list[str]
) -> None:
    member = callers.headers(MEMBER)
    model = _script(
        app,
        assistant=[
            RUN_CHILD,
            _approve_last("run_agent"),
            _approve_last("continue_paused_run"),
        ],
        child=[
            [("run_sql", {"statement": DELETE})],
            [("run_sql", {"statement": UPDATE})],
        ],
    )

    first = _run(app, member)
    second = _decide(app, member, first, confirmed=True)

    assert ran == [DELETE]
    again = model.last("continue_paused_run")
    assert again["status"] == "PAUSED"
    assert _pending_call(second)["calls"] == [
        {"tool_name": "run_sql", "tool_args": {"statement": UPDATE}}
    ]

    done = _decide(app, member, second, confirmed=True)
    assert done["status"] == "COMPLETED"
    assert ran == [DELETE, UPDATE]
    assert model.last("continue_paused_run")["status"] == "COMPLETED"


def test_a_streamed_run_pauses_and_continues_the_same_way(
    app: FastAPI, callers: Callers, ran: list[str]
) -> None:
    member = callers.headers(MEMBER)
    model = _script(
        app,
        assistant=[RUN_CHILD, _approve_last("run_agent")],
        child=[[("run_sql", {"statement": DELETE})]],
    )
    client = TestClient(app)

    def events(response: Any) -> list[dict[str, Any]]:
        assert response.status_code == 200, response.text
        return [
            json.loads(line.removeprefix("data: "))
            for line in response.text.splitlines()
            if line.startswith("data: ")
        ]

    started = events(
        client.post(
            "/teams/superagent/runs",
            data={"message": "go", "stream": "true"},
            headers=member,
        )
    )
    [paused] = [e for e in started if e.get("event") == "TeamRunPaused"]
    [requirement] = paused["requirements"]
    assert requirement["tool_execution"]["tool_name"] == "continue_paused_run"
    assert ran == []

    finished = events(
        client.post(
            f"/teams/superagent/runs/{paused['run_id']}/continue",
            data={
                "requirements": json.dumps([{**requirement, "confirmation": True}]),
                "session_id": paused["session_id"],
                "stream": "true",
            },
            headers=member,
        )
    )
    assert any(e.get("event") == "TeamRunCompleted" for e in finished), finished
    assert ran == [DELETE]
    assert model.last("continue_paused_run")["status"] == "COMPLETED"


def test_a_team_child_paused_on_its_members_call_is_approved_the_same_way(
    build: Callable[..., FastAPI],
    callers: Callers,
    run_sql: Any,
    ran: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A team run pauses on its member's call; agno's team continue path
    takes the confirmed requirement as it does an agent's."""
    monkeypatch.setattr(models_mod, "_followers", [])
    member_agent = Agent(
        id="sql-runner",
        name="sql-runner",
        tools=[run_sql],
        model=_Driven([[("run_sql", {"statement": DELETE})]]),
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
                        {"member_id": "sql-runner", "task": "clean up"},
                    )
                ]
            ]
        ),
    )
    app = build(teams=[team], **COMPANY)
    app.state.internal_service_token = INTERNAL_TOKEN
    manager = _os(app)._manager
    assert manager is not None
    manager.team.model = model = _Driven(
        [
            [("run_team", {"team_id": "order-desk", "message": "clean up"})],
            _approve_last("run_team"),
        ]
    )
    member = callers.headers(MEMBER)

    paused = _run(app, member)
    args = _pending_call(paused)
    assert (args["component_type"], args["component_id"]) == ("team", "order-desk")
    assert args["calls"] == [
        {"tool_name": "run_sql", "tool_args": {"statement": DELETE}}
    ]

    _decide(app, member, paused, confirmed=True)

    assert ran == [DELETE]
    assert model.last("continue_paused_run")["status"] == "COMPLETED"


# --------------------------------------------------------------------------
# Refused
# --------------------------------------------------------------------------


def test_arguments_that_differ_from_the_pending_call_continue_nothing(
    app: FastAPI, callers: Callers, ran: list[str]
) -> None:
    """The model cannot show one statement and run another: on approval the
    tool compares its arguments with the child's pending call first."""
    member = callers.headers(MEMBER)
    shown = [{"tool_name": "run_sql", "tool_args": {"statement": "SELECT 1"}}]
    model = _script(
        app,
        assistant=[RUN_CHILD, _approve_last("run_agent", calls=shown)],
        child=[[("run_sql", {"statement": DELETE})]],
    )

    paused = _run(app, member)
    assert _pending_call(paused)["calls"] == shown
    _decide(app, member, paused, confirmed=True)

    assert ran == []
    error = model.last("continue_paused_run")["error"]
    assert "nothing was continued" in error and DELETE in error
    assert _child_run(app, model.last("run_agent")).status == RunStatus.paused


def test_a_missing_run_and_another_callers_run_are_refused(
    app: FastAPI, callers: Callers, ran: list[str]
) -> None:
    member, admin = callers.headers(MEMBER), callers.headers(ADMIN)
    model = _script(
        app,
        assistant=[RUN_CHILD, _approve_last("run_agent", run_id="missing")],
        child=[[("run_sql", {"statement": DELETE})]],
    )
    paused = _run(app, member)
    _decide(app, member, paused, confirmed=True)
    assert model.last("continue_paused_run") == {"error": _NOT_HERE}
    child = model.last("run_agent")

    # An admin's chat cannot approve the member's child run either.
    intruder = _script(app, assistant=[[_approve(child)]], child=[])
    _decide(app, admin, _run(app, admin), confirmed=True)
    assert intruder.last("continue_paused_run") == {"error": _NOT_HERE}

    assert ran == []
    assert _child_run(app, child).status == RunStatus.paused


def test_a_run_that_is_not_paused_is_refused(
    app: FastAPI, callers: Callers, ran: list[str]
) -> None:
    member = callers.headers(MEMBER)
    model = _script(
        app,
        assistant=[RUN_CHILD, _approve_last("run_agent")],
        child=[[("run_sql", {"statement": DELETE})]],
    )
    paused = _run(app, member)
    _decide(app, member, paused, confirmed=True)
    child = model.last("run_agent")
    assert ran == [DELETE]

    # The same chat approves the finished run again.
    again = _script(app, assistant=[[_approve(child)]], child=[])
    _decide(app, member, _run(app, member, session_id=paused["session_id"]), True)
    assert again.last("continue_paused_run") == {
        "error": "The run is not paused on an approval."
    }
    assert ran == [DELETE]


# --------------------------------------------------------------------------
# Reject
# --------------------------------------------------------------------------


def test_rejecting_leaves_the_childs_call_rejected_with_the_note(
    app: FastAPI, callers: Callers, ran: list[str]
) -> None:
    member = callers.headers(MEMBER)

    def reject(model: _Driven) -> list[Call]:
        child = model.last("run_agent")
        return [
            (
                "reject_paused_run",
                {
                    "run_id": child["run_id"],
                    "session_id": child["session_id"],
                    "component_type": "agent",
                    "component_id": "ibmi-agent",
                    "note": "not during month end",
                },
            )
        ]

    model = _script(
        app,
        assistant=[RUN_CHILD, _approve_last("run_agent"), reject],
        child=[[("run_sql", {"statement": DELETE})]],
    )
    paused = _run(app, member)

    done = _decide(app, member, paused, confirmed=False, note="not during month end")

    assert done["status"] == "COMPLETED"
    assert ran == []
    assert model.last("reject_paused_run")["status"] == "COMPLETED"
    stored = _child_run(app, model.last("run_agent"))
    assert stored.status == RunStatus.completed
    [call] = [t for t in stored.tools if t.tool_name == "run_sql"]
    assert (call.confirmed, call.confirmation_note) == (
        False,
        f"{REJECTED}: not during month end",
    )


@pytest.mark.parametrize(
    "note", ["Use the test partition instead", "ok", "Rejected via CLI"]
)
def test_a_rejection_with_a_free_text_note_reaches_the_model_as_a_rejection(
    app: FastAPI, callers: Callers, ran: list[str], note: str
) -> None:
    """agno hands the model only the note as continue_paused_run's result, so
    the prompt tells it how to tell a rejection apart: only an approval returns
    a JSON object. agno's runner rule to leave a PAUSED run to the platform is
    replaced, and the note goes on to the child."""
    member = callers.headers(MEMBER)

    def reject(model: _Driven) -> list[Call]:
        [*_, (_, shown)] = [r for r in model.results if r[0] == "continue_paused_run"]
        assert shown == note  # not a JSON object: the rule's case for a rejection
        child = model.last("run_agent")
        return [
            (
                "reject_paused_run",
                {
                    "run_id": child["run_id"],
                    "session_id": child["session_id"],
                    "component_type": "agent",
                    "component_id": "ibmi-agent",
                    "note": shown,
                },
            )
        ]

    model = _script(
        app,
        assistant=[RUN_CHILD, _approve_last("run_agent"), reject],
        child=[[("run_sql", {"statement": DELETE})]],
    )
    paused = _run(app, member)
    assert "It is a JSON object (it starts with {) only when" in model.system
    assert "follow the approval rules in your instructions" in model.system
    assert "resumed through the platform" not in model.system

    done = _decide(app, member, paused, confirmed=False, note=note)

    assert done["status"] == "COMPLETED"
    assert ran == []
    stored = _child_run(app, model.last("run_agent"))
    assert stored.status == RunStatus.completed
    [call] = [t for t in stored.tools if t.tool_name == "run_sql"]
    assert (call.confirmed, call.confirmation_note) == (False, f"{REJECTED}: {note}")


def test_a_queued_background_run_pauses_and_continues_in_the_worker(
    build: Callable[..., FastAPI],
    callers: Callers,
    child: Agent,
    ran: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With the durable queue up, Ixora Assistant's background run and its
    continue run in agno's worker, outside any request: the child continues
    there for the same caller. The queue runs on agno's in-memory store (the
    durable store needs Postgres), without the scheduler."""
    import time

    import app.factory as factory
    from agno.job_queue.store import InMemoryQueueStore

    store = InMemoryQueueStore()
    monkeypatch.setattr(
        factory,
        "QueueConfig",
        lambda **kwargs: QueueConfig(**kwargs, db=store),
    )
    monkeypatch.setattr(models_mod, "_followers", [])
    app = build(agents=[child], **{**COMPANY, "scheduler": False})
    app.state.internal_service_token = INTERNAL_TOKEN
    member = callers.headers(MEMBER)
    model = _script(
        app,
        assistant=[RUN_CHILD, _approve_last("run_agent")],
        child=[[("run_sql", {"statement": DELETE})]],
    )

    def wait(client: TestClient, run_id: str, session_id: str, status: str) -> Any:
        for _ in range(200):
            got = client.get(
                f"/teams/superagent/runs/{run_id}",
                params={"session_id": session_id},
                headers=member,
            )
            if got.status_code == 200 and got.json().get("status") == status:
                return got.json()
            time.sleep(0.05)
        raise AssertionError(f"run {run_id} never reached {status}: {got.text}")

    with TestClient(app) as client:
        assert app.state.queue_worker is not None
        accepted = client.post(
            "/teams/superagent/runs",
            data={"message": "go", "stream": "false", "background": "true"},
            headers=member,
        )
        assert accepted.status_code == 202, accepted.text
        run_id, session_id = accepted.json()["run_id"], accepted.json()["session_id"]
        paused = wait(client, run_id, session_id, "PAUSED")
        assert _pending_call(paused)["calls"] == [
            {"tool_name": "run_sql", "tool_args": {"statement": DELETE}}
        ]
        assert ran == []

        continued = client.post(
            f"/teams/superagent/runs/{run_id}/continue",
            data={
                "requirements": json.dumps(
                    [{**r, "confirmation": True} for r in _unresolved(paused)]
                ),
                "session_id": session_id,
                "stream": "false",
                "background": "true",
            },
            headers=member,
        )
        assert continued.status_code == 202, continued.text
        wait(client, run_id, session_id, "COMPLETED")

    assert ran == [DELETE]
    assert model.last("continue_paused_run")["status"] == "COMPLETED"
