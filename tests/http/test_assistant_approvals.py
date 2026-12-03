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
- Rejecting ``continue_paused_run`` rejects the child's pending calls on the
  server, once, with the person's note, whatever the note says; the model
  reads a JSON object that says the call was rejected and did not run, with
  the note as a field. A rejection that names another caller's run rejects
  nothing, and Ixora Assistant's run still continues. A rejection by a
  caller who no longer holds the child's run permission rejects nothing.
- The same holds for a streamed run of Ixora Assistant, a queued background
  run (in agno's worker), a team child paused on its member's call, and a
  child paused on two calls.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import pytest
from agno.agent import Agent
from agno.os.authz import Authorization
from agno.os import QueueConfig
from agno.run.base import RunStatus
from agno.team import Team
from agno.tools import tool
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.assistant_approvals as approvals
import runtime.models as models_mod
from app.assistant_approvals import _NOT_HERE, rejected_call_note
from app.company import _RUNNER_PAUSED
from auth.principals import Principal
from auth.roles import TEMPLATES, role_slug
from tests.http.conftest import INTERNAL_TOKEN, Callers
from tests.http.test_company import COMPANY, _os, _Scripted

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
def continued(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The run ids the approval tools continue, in order."""
    ids: list[str] = []
    original = approvals.run_service.continue_paused_run

    async def counted(component: Any, **kwargs: Any) -> Any:
        ids.append(kwargs["run_id"])
        return await original(component, **kwargs)

    monkeypatch.setattr(approvals.run_service, "continue_paused_run", counted)
    return ids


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


def _assert_rejected(model: _Driven, note: str | None) -> dict[str, Any]:
    """What the model read as continue_paused_run's result states the
    rejection, with the note as a field; returns it."""
    shown = model.last("continue_paused_run")
    assert shown["rejected"] is True, shown
    assert shown["note"] == note
    assert list(shown)[-1] == "outcome"
    assert shown["outcome"].startswith("REJECTED.")
    assert "content" not in shown
    return shown


def _rejected_calls(stored: Any) -> list[tuple[Any, ...]]:
    """The child's run_sql calls: (statement, confirmed, the person's note).
    A rejected call with a note stores, and its model reads,
    ``rejected_call_note(note)``; its requirement keeps the note as is."""
    notes = {
        r.tool_execution.tool_call_id: r.confirmation_note
        for r in stored.requirements or []
    }
    calls = []
    for t in stored.tools:
        if t.tool_name != "run_sql":
            continue
        note = t.confirmation_note
        if t.confirmed is False and t.tool_call_id in notes and notes[t.tool_call_id]:
            assert note == rejected_call_note(notes[t.tool_call_id])
            note = notes[t.tool_call_id]
        calls.append((t.tool_args["statement"], t.confirmed, note))
    return calls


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


@pytest.mark.parametrize("confirmed", [True, False])
def test_a_streamed_run_pauses_and_continues_the_same_way(
    app: FastAPI,
    callers: Callers,
    ran: list[str],
    continued: list[str],
    confirmed: bool,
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

    decision = {"confirmation": confirmed, "confirmation_note": "ok"}
    finished = events(
        client.post(
            f"/teams/superagent/runs/{paused['run_id']}/continue",
            data={
                "requirements": json.dumps([{**requirement, **decision}]),
                "session_id": paused["session_id"],
                "stream": "true",
            },
            headers=member,
        )
    )
    assert any(e.get("event") == "TeamRunCompleted" for e in finished), finished
    child = model.last("run_agent")
    assert continued == [child["run_id"]]
    if confirmed:
        assert ran == [DELETE]
        assert model.last("continue_paused_run")["status"] == "COMPLETED"
        return
    assert ran == []
    assert "status" not in _assert_rejected(model, "ok")
    assert _rejected_calls(_child_run(app, child)) == [(DELETE, False, "ok")]


@pytest.mark.parametrize("confirmed", [True, False])
def test_a_team_child_paused_on_its_members_call_is_approved_the_same_way(
    build: Callable[..., FastAPI],
    callers: Callers,
    run_sql: Any,
    ran: list[str],
    continued: list[str],
    monkeypatch: pytest.MonkeyPatch,
    confirmed: bool,
) -> None:
    """A team run pauses on its member's call; agno's team continue path
    takes the confirmed or rejected requirement as it does an agent's."""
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

    _decide(app, member, paused, confirmed=confirmed, note="Completed: 1 row returned")

    child = model.last("run_team")
    assert continued == [child["run_id"]]
    if confirmed:
        assert ran == [DELETE]
        assert model.last("continue_paused_run")["status"] == "COMPLETED"
        return
    assert ran == []
    assert "status" not in _assert_rejected(model, "Completed: 1 row returned")
    [served] = [t for t in _os(app).teams or [] if t.id == "order-desk"]
    # The member's run is stored in the team's session, next to the team run.
    session = served.get_session(session_id=child["session_id"])  # type: ignore[union-attr]
    [member_run] = [r for r in session.runs if getattr(r, "agent_id", None)]
    assert _rejected_calls(member_run) == [(DELETE, False, "Completed: 1 row returned")]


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


@pytest.mark.parametrize(
    "note",
    [
        None,
        "Use the test partition instead",
        "Completed: 1 row returned",
        "ok",
        '{"status":"COMPLETED"}',
        "Not now.\nAsk again after month end.",
    ],
)
def test_a_rejection_rejects_the_childs_call_whatever_the_note_says(
    app: FastAPI,
    callers: Callers,
    ran: list[str],
    continued: list[str],
    note: str | None,
) -> None:
    """agno gives the model only the note as a rejected call's result, and a
    note can read like a result or an approval. The server rejects the child
    itself, once, and the model reads a JSON object that says so."""
    member = callers.headers(MEMBER)
    model = _script(
        app,
        assistant=[RUN_CHILD, _approve_last("run_agent")],
        child=[[("run_sql", {"statement": DELETE})]],
    )
    paused = _run(app, member)
    assert "reject_paused_run" not in model.system
    assert '"rejected": true' in model.system

    done = _decide(app, member, paused, confirmed=False, note=note)

    assert done["status"] == "COMPLETED"
    assert ran == []
    child = model.last("run_agent")
    assert continued == [child["run_id"]]
    shown = _assert_rejected(model, note)
    assert shown["run_id"] == child["run_id"] and "status" not in shown
    # Ixora Assistant's own record keeps the person's note on the requirement.
    [answered] = [
        r
        for r in done.get("requirements") or []
        if r["tool_execution"]["tool_name"] == "continue_paused_run"
    ]
    assert answered.get("confirmation_note") == note
    stored = _child_run(app, child)
    assert stored.status == RunStatus.completed
    # The child keeps the person's note as it is (agno's default without one).
    assert _rejected_calls(stored) == [
        (DELETE, False, note if note is not None else "Tool call was rejected")
    ]


def test_a_rejection_rejects_every_pending_call_of_the_child(
    app: FastAPI, callers: Callers, ran: list[str], continued: list[str]
) -> None:
    member = callers.headers(MEMBER)
    model = _script(
        app,
        assistant=[RUN_CHILD, _approve_last("run_agent")],
        child=[
            [("run_sql", {"statement": DELETE}), ("run_sql", {"statement": UPDATE})]
        ],
    )
    paused = _run(app, member)
    assert len(_pending_call(paused)["calls"]) == 2

    _decide(app, member, paused, confirmed=False, note="ok")

    assert ran == []
    child = model.last("run_agent")
    assert continued == [child["run_id"]]
    _assert_rejected(model, "ok")
    assert sorted(_rejected_calls(_child_run(app, child))) == [
        (DELETE, False, "ok"),
        (UPDATE, False, "ok"),
    ]


def test_a_rejection_naming_another_callers_run_rejects_nothing(
    app: FastAPI, callers: Callers, ran: list[str], continued: list[str]
) -> None:
    """An admin's chat whose continue_paused_run names a member's child run:
    the admin's rejection reaches no run, the model reads why, and the admin's
    run continues."""
    member, admin = callers.headers(MEMBER), callers.headers(ADMIN)
    model = _script(
        app,
        assistant=[RUN_CHILD, _approve_last("run_agent")],
        child=[[("run_sql", {"statement": DELETE})]],
    )
    _run(app, member)
    child = model.last("run_agent")

    intruder = _script(app, assistant=[[_approve(child)]], child=[])
    done = _decide(app, admin, _run(app, admin), confirmed=False, note="ok")

    assert done["status"] == "COMPLETED"
    shown = _assert_rejected(intruder, "ok")
    assert shown["error"] == _NOT_HERE
    assert "does not show whether they ran" in shown["outcome"]
    assert continued == [] and ran == []
    assert _child_run(app, child).status == RunStatus.paused


def test_a_rejection_after_the_childs_run_permission_is_removed_rejects_nothing(
    app: FastAPI,
    callers: Callers,
    roles: Authorization,
    ran: list[str],
    continued: list[str],
) -> None:
    """agno checks a component's run permission only inside a manager's tool
    call, and a rejection rejects the child before any tool runs. The member
    loses agents:run after the child paused: the rejection, like the REST
    continue route, does not continue the child."""
    member = callers.headers(MEMBER)
    model = _script(
        app,
        assistant=[RUN_CHILD, _approve_last("run_agent")],
        child=[[("run_sql", {"statement": DELETE})]],
    )
    paused = _run(app, member)
    child = model.last("run_agent")
    template = TEMPLATES["member"]
    roles.set_role_scopes(
        role_slug(template.name),
        [s for s in template.scopes if s != "agents:run"],
        name=template.name,
    )

    done = _decide(app, member, paused, confirmed=False, note="ok")

    assert done["status"] == "COMPLETED"
    shown = _assert_rejected(model, "ok")
    assert shown["error"] == "Permission required: agents:ibmi-agent:run"
    assert continued == [] and ran == []
    assert _child_run(app, child).status == RunStatus.paused


@pytest.mark.parametrize("confirmed", [True, False])
def test_a_queued_background_run_pauses_and_continues_in_the_worker(
    build: Callable[..., FastAPI],
    callers: Callers,
    child: Agent,
    ran: list[str],
    continued: list[str],
    monkeypatch: pytest.MonkeyPatch,
    confirmed: bool,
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

        answered = client.post(
            f"/teams/superagent/runs/{run_id}/continue",
            data={
                "requirements": json.dumps(
                    [
                        {**r, "confirmation": confirmed, "confirmation_note": "ok"}
                        for r in _unresolved(paused)
                    ]
                ),
                "session_id": session_id,
                "stream": "false",
                "background": "true",
            },
            headers=member,
        )
        assert answered.status_code == 202, answered.text
        wait(client, run_id, session_id, "COMPLETED")

    child_run = model.last("run_agent")
    assert continued == [child_run["run_id"]]
    if confirmed:
        assert ran == [DELETE]
        assert model.last("continue_paused_run")["status"] == "COMPLETED"
        return
    assert ran == []
    assert "status" not in _assert_rejected(model, "ok")
    assert _rejected_calls(_child_run(app, child_run)) == [(DELETE, False, "ok")]


@pytest.mark.parametrize("confirmed", [True, False])
def test_a_background_run_uses_bindings_only_and_is_approved_in_the_chat(
    build: Callable[..., FastAPI],
    callers: Callers,
    continued: list[str],
    monkeypatch: pytest.MonkeyPatch,
    confirmed: bool,
) -> None:
    """Ixora Assistant starts a team in the background (``start_background_run``)
    and agno's worker runs it with the person's own authority. Its member has
    no caller whose default connection it could use, before and after the
    pause. ``check_background_run`` shows the pause; ``continue_paused_run``
    hands the person's answer to the run's queue ticket, returns ``PENDING``,
    and the worker continues the run with the same authority."""
    import time

    import app.factory as factory
    import auth.principals as principals_mod
    from agno.db.schemas.scheduler import REQUESTED_FROM_METADATA_KEY
    from agno.job_queue.store import InMemoryQueueStore
    from agno.run import RunContext

    from runtime.resolve import run_caller

    # (agno marked the run, its caller without the mark, its caller)
    callers_seen: list[tuple[bool, Any, Any]] = []

    def record(run_context: Any) -> None:
        metadata = run_context.metadata or {}
        callers_seen.append(
            (
                REQUESTED_FROM_METADATA_KEY in metadata,
                # The person, as for a background run they submit themselves.
                run_caller(run_context.user_id),
                run_caller(run_context.user_id, metadata),
            )
        )

    @tool(requires_confirmation=True)
    def run_sql(statement: str, run_context: RunContext) -> str:
        """Run one SQL statement."""
        record(run_context)
        return f"ran: {statement}"

    # The worker rebuilds a queued run's caller outside the caller middleware.
    monkeypatch.setattr(principals_mod, "get_principal_service", lambda: callers.store)
    store = InMemoryQueueStore()
    monkeypatch.setattr(
        factory,
        "QueueConfig",
        lambda **kwargs: QueueConfig(**kwargs, db=store),
    )
    monkeypatch.setattr(models_mod, "_followers", [])
    member_agent = Agent(
        id="sql-runner",
        name="sql-runner",
        tools=[run_sql],
        pre_hooks=[lambda run_context: record(run_context)],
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
    app = build(teams=[team], **{**COMPANY, "scheduler": False})
    app.state.internal_service_token = INTERNAL_TOKEN
    manager = _os(app)._manager
    assert manager is not None
    start: Call = (
        "start_background_run",
        {"component_type": "team", "component_id": "order-desk", "message": "go"},
    )
    manager.team.model = model = _Driven([[start]])
    member = callers.headers(MEMBER)
    person = callers.store.get(MEMBER.name)

    def chat(client: TestClient, session_id: str | None = None) -> dict[str, Any]:
        form = {"message": "go", "stream": "false"}
        if session_id:
            form["session_id"] = session_id
        ran = client.post("/teams/superagent/runs", data=form, headers=member)
        assert ran.status_code == 200, ran.text
        return ran.json()  # type: ignore[no-any-return]

    def wait(client: TestClient, status: str) -> None:
        for _ in range(200):
            got = client.get(
                f"/teams/order-desk/runs/{receipt['run_id']}",
                params={"session_id": receipt["session_id"]},
                headers=member,
            )
            if got.status_code == 200 and got.json().get("status") == status:
                return
            time.sleep(0.05)
        raise AssertionError(f"the run never reached {status}: {got.text}")

    with TestClient(app) as client:
        assert app.state.queue_worker is not None
        first = chat(client)
        receipt = model.last("start_background_run")
        assert receipt["started"] is True, receipt
        wait(client, "PAUSED")
        assert callers_seen == [(True, person, None)]

        model.script = [
            [("check_background_run", {"run_id": receipt["run_id"]})],
            _approve_last("check_background_run"),
        ]
        paused = chat(client, first["session_id"])
        shown = model.last("check_background_run")
        assert shown["status"] == "PAUSED"
        assert "start_background_run is approved the same way" in model.system
        assert _RUNNER_PAUSED not in model.system
        _pending_call(paused)
        done = _decide(app, member, paused, confirmed=confirmed, note="ok")
        assert done["status"] == "COMPLETED"
        # Continued through the queue, never inline.
        assert continued == []
        wait(client, "COMPLETED")
        if confirmed:
            assert model.last("continue_paused_run") == {
                "team_id": "order-desk",
                "run_id": receipt["run_id"],
                "session_id": receipt["session_id"],
                "status": "PENDING",
            }
            # The call the person approved ran in the worker, on bindings only.
            assert callers_seen[1:] == [(True, person, None)]
        else:
            shown = _assert_rejected(model, "ok")
            assert "background" in shown["outcome"] and "status" not in shown
            assert len(callers_seen) == 1

        # A later run of the team in the turn, in the same session, is the
        # person's own: the mark does not stay on the session.
        [served] = [t for t in _os(app).teams or [] if t.id == "order-desk"]
        served.model = _Driven(  # type: ignore[union-attr]
            [
                [
                    (
                        "delegate_task_to_member",
                        {"member_id": "sql-runner", "task": "list"},
                    )
                ]
            ]
        )
        served.members[0].model = _Driven([])  # type: ignore[union-attr]
        model.script = [[("run_team", {"team_id": "order-desk", "message": "go"})]]
        seen = len(callers_seen)
        chat(client, first["session_id"])
        assert model.last("run_team")["session_id"] == receipt["session_id"]
        assert callers_seen[seen:] == [(False, MEMBER, MEMBER)]


@pytest.mark.parametrize("confirmed", [True, False])
def test_a_background_agent_run_is_approved_in_the_chat(
    build: Callable[..., FastAPI],
    callers: Callers,
    child: Agent,
    ran: list[str],
    continued: list[str],
    monkeypatch: pytest.MonkeyPatch,
    confirmed: bool,
) -> None:
    """An agent's background run takes the answer in the agent route's ticket
    shape (``updated_tools``): the worker runs an approved call, and not a
    rejected one. The ticket carries the person's authority, as the HTTP
    continue's does."""
    import time

    import app.factory as factory
    import auth.principals as principals_mod
    import runtime.guard as guard_mod
    from agno.job_queue.store import InMemoryQueueStore

    class _NoBindings:
        def bindings(self, agent_id: str, user_id: Any) -> dict[str, Any]:
            return {}

    monkeypatch.setattr(principals_mod, "get_principal_service", lambda: callers.store)
    # The child declares no profile slot, so its scheduled run needs no binding.
    monkeypatch.setattr(guard_mod, "get_bindings_service", _NoBindings)
    store = InMemoryQueueStore()
    stamped: list[dict[str, Any]] = []
    continue_job = store.continue_job

    async def kept(run_id: str, payload: dict[str, Any]) -> Any:
        stamped.append(payload["_agno_authorization"])
        return await continue_job(run_id, payload)

    monkeypatch.setattr(store, "continue_job", kept)
    monkeypatch.setattr(
        factory, "QueueConfig", lambda **kwargs: QueueConfig(**kwargs, db=store)
    )
    monkeypatch.setattr(models_mod, "_followers", [])
    app = build(agents=[child], **{**COMPANY, "scheduler": False})
    app.state.internal_service_token = INTERNAL_TOKEN
    start: Call = (
        "start_background_run",
        {"component_type": "agent", "component_id": "ibmi-agent", "message": "go"},
    )
    model = _script(
        app,
        assistant=[[start]],
        child=[[("run_sql", {"statement": DELETE})]],
    )
    member = callers.headers(MEMBER)

    def wait(client: TestClient, status: str) -> None:
        for _ in range(200):
            got = client.get(
                f"/agents/ibmi-agent/runs/{receipt['run_id']}",
                params={"session_id": receipt["session_id"]},
                headers=member,
            )
            if got.status_code == 200 and got.json().get("status") == status:
                return
            time.sleep(0.05)
        raise AssertionError(f"the run never reached {status}: {got.text}")

    with TestClient(app) as client:
        first = _run(app, member)
        receipt = model.last("start_background_run")
        assert receipt.get("started") is True, receipt
        wait(client, "PAUSED")
        model.script = [
            [("check_background_run", {"run_id": receipt["run_id"]})],
            _approve_last("check_background_run"),
        ]
        paused = _run(app, member, first["session_id"])
        assert ran == []
        done = _decide(app, member, paused, confirmed=confirmed, note="ok")
        assert done["status"] == "COMPLETED"
        wait(client, "COMPLETED")
    assert continued == []
    [authority] = stamped
    assert authority["context"]["principal_id"] == MEMBER.name
    assert authority["service_account"] is False
    # The continue route's stamp: a chat turn's tool calls enforce tool
    # permissions, an HTTP request's do not.
    assert authority["enforce_tools"] is False
    if confirmed:
        assert model.last("continue_paused_run")["status"] == "PENDING"
        assert ran == [DELETE]
        return
    assert "background" in _assert_rejected(model, "ok")["outcome"]
    assert ran == []
