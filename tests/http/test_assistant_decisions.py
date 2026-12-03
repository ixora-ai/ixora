"""Decision rows for the schedule changes Ixora Assistant makes from the chat
(``app.assistant_decisions``), through the real tools (``pause_schedule``,
``delete_schedule``) on the app ``app.factory.create_agent_os`` builds with
Company on, and a recording sink where AgentOS puts the decision sink.

- A member who pauses their own Routine: one allowed row, the member as the
  actor, the Routine's pause route as the target, with Ixora Assistant's
  mark.
- A member who pauses another person's Routine: one denied row
  (``not_owner``), and the Routine keeps running.
- A member who pauses a Company schedule: one denied row (``admin_only``),
  refused by the tool before any handler.
- A member who deletes their own plain schedule, after confirming: one
  allowed row for ``DELETE /schedules/<id>``.
- A member who deletes their own Routine: one denied row, at the
  confirmation step, before the person is asked (deleting a Routine is an
  admin's).
- With the app running: turning a Routine's auto-accept off records the
  Routine's ``PATCH`` route, allowed for the member's own Routine and
  ``not_owner`` for another person's.
- The same change over REST gets no row with the mark.
"""

from __future__ import annotations

import json
from collections.abc import Callable

import pytest
from agno.agent import Agent

from agno.scheduler import ScheduleManager
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.assistant_decisions import ASSISTANT
from tests.fakes.audit_sink import RecordingSink
from tests.http.conftest import INTERNAL_TOKEN, Callers
from tests.http.test_company import _os, _Scripted
from tests.http.test_company_access import (
    ADMIN,
    COMPANY,
    MEMBER,
    OTHER,
    _Company,
    _records,
    _tool_results,
    company,  # noqa: F401 (fixture)
)


def _sink(app: FastAPI) -> RecordingSink:
    sink = RecordingSink()
    app.state.authz_audit = sink
    return sink


def _marked(sink: RecordingSink) -> list[tuple[str, str | None, str, str | None]]:
    """``(action, actor, target, reason)`` of each row with Ixora Assistant's
    mark."""
    return [
        (action, actor, target, reason)
        for action, actor, target, _, reason in sink.decisions()
        if target.endswith(ASSISTANT)
    ]


def test_a_member_pausing_their_own_routine_is_recorded_as_allowed(
    company: FastAPI,  # noqa: F811
    callers: Callers,
) -> None:
    routine = _records(_Company(company, callers, MEMBER), "Mine")["routine"]
    sink = _sink(company)

    [result] = _tool_results(
        company,
        callers.headers(MEMBER),
        [("pause_schedule", {"schedule": routine["id"]})],
    )

    assert result.startswith("Paused"), result
    [(action, actor, target, reason)] = _marked(sink)
    assert (action, actor, reason) == ("access.allowed", "devuser", None)
    assert target == f"POST /company/routines/{routine['id']}/pause {ASSISTANT}"
    [event] = [e for e in sink.events if e.target == target]
    assert event.metadata["required"]


def test_a_member_pausing_another_persons_routine_is_recorded_as_refused(
    company: FastAPI,  # noqa: F811
    callers: Callers,
) -> None:
    theirs = _records(_Company(company, callers, OTHER), "Theirs")["routine"]
    sink = _sink(company)

    [result] = _tool_results(
        company,
        callers.headers(MEMBER),
        [("pause_schedule", {"schedule": theirs["id"]})],
    )

    assert result.startswith("Not done"), result
    assert _marked(sink) == [
        (
            "access.denied",
            "devuser",
            f"POST /company/routines/{theirs['id']}/pause {ASSISTANT}",
            "not_owner",
        )
    ]
    other = _Company(company, callers, OTHER)
    assert other.call("GET", f"/routines/{theirs['id']}").json()["enabled"] is True


def test_a_member_pausing_a_company_schedule_is_recorded_as_refused(
    company: FastAPI,  # noqa: F811
    callers: Callers,
) -> None:
    """A Company schedule that names no Goal is an admin's to change: the
    tool refuses this itself, before any handler."""
    db = _os(company).db
    schedule = ScheduleManager(db).create(
        name="cleanup", cron="0 3 * * *", endpoint="/agents/ibmi-agent/runs"
    )
    db.delete_schedule(schedule.id)  # ownership moves only through agno's APIs
    db.create_schedule({**schedule.to_dict(), "managed_by": "company"})
    sink = _sink(company)

    [result] = _tool_results(
        company,
        callers.headers(MEMBER),
        [("pause_schedule", {"schedule": schedule.id})],
    )

    assert result.startswith("Not done"), result
    assert _marked(sink) == [
        (
            "access.denied",
            "devuser",
            f"POST /schedules/{schedule.id}/disable {ASSISTANT}",
            "admin_only",
        )
    ]


def test_deleting_a_plain_schedule_is_recorded(
    company: FastAPI,  # noqa: F811
    callers: Callers,
) -> None:
    """``delete_schedule`` asks the person first; the confirmation step
    records nothing, the delete one allowed row."""
    schedule = ScheduleManager(_os(company).db).create(
        name="nightly",
        cron="0 2 * * *",
        endpoint="/agents/ibmi-agent/runs",
        payload={"message": "hi"},
        user_id=MEMBER.name,
    )
    sink = _sink(company)
    member = callers.headers(MEMBER)
    manager = _os(company)._manager
    assert manager is not None
    manager.team.model = model = _Scripted(
        [[("delete_schedule", {"schedule_id": schedule.id, "name": "nightly"})]]
    )
    client = TestClient(company)
    paused = client.post(
        "/teams/superagent/runs",
        data={"message": "go", "stream": "false"},
        headers=member,
    ).json()
    assert paused["status"] == "PAUSED", paused
    assert _marked(sink) == []
    done = client.post(
        f"/teams/superagent/runs/{paused['run_id']}/continue",
        data={
            "requirements": json.dumps(
                [{**r, "confirmation": True} for r in paused["requirements"]]
            ),
            "session_id": paused["session_id"],
            "stream": "false",
        },
        headers=member,
    )
    assert done.status_code == 200, done.text
    [(_, result)] = model.results
    assert result.startswith("Deleted"), result
    assert _marked(sink) == [
        (
            "access.allowed",
            "devuser",
            f"DELETE /schedules/{schedule.id} {ASSISTANT}",
            None,
        )
    ]
    assert ScheduleManager(_os(company).db).get(schedule.id) is None


def test_the_same_change_over_rest_gets_no_assistant_row(
    company: FastAPI,  # noqa: F811
    callers: Callers,
) -> None:
    """An admin resuming a Routine through ``/schedules/{id}/enable`` reaches
    the same Routine handler with the route's own request, which the gate
    records."""
    routine = _records(_Company(company, callers, MEMBER), "Mine")["routine"]
    admin = _Company(company, callers, ADMIN)
    assert admin.call("POST", f"/routines/{routine['id']}/pause").status_code == 200
    sink = _sink(company)

    resumed = TestClient(company).post(
        f"/schedules/{routine['id']}/enable", headers=callers.headers(ADMIN)
    )

    assert resumed.status_code == 200, resumed.text
    assert _marked(sink) == []
    assert any(
        target.startswith("POST /schedules/") for _, _, target, *_ in sink.decisions()
    )


def test_a_member_deleting_their_own_routine_is_recorded_as_refused(
    company: FastAPI,  # noqa: F811
    callers: Callers,
) -> None:
    """Deleting a Routine is an admin's: the tool refuses it at the
    confirmation step, so the person is never asked."""
    routine = _records(_Company(company, callers, MEMBER), "Mine")["routine"]
    sink = _sink(company)

    [result] = _tool_results(
        company,
        callers.headers(MEMBER),
        [("delete_schedule", {"schedule_id": routine["id"], "name": "daily"})],
    )

    assert result.startswith("Not done"), result
    assert _marked(sink) == [
        (
            "access.denied",
            "devuser",
            f"DELETE /company/routines/{routine['id']} {ASSISTANT}",
            None,
        )
    ]


def test_with_the_app_running_auto_accept_and_pause_are_recorded(
    build: Callable[..., FastAPI],
    callers: Callers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With the lifespan running, the tools reach the handlers through the
    served app agno keeps (``_manager_app``, ``_company_app``), and the rows
    reach that app's sink. Turning a Routine's auto-accept off goes through
    the Routine's ``PATCH`` handler."""
    import app.factory as factory
    from agno.job_queue.store import InMemoryQueueStore
    from agno.os import AgentOS, QueueConfig

    import auth.principals
    import runtime.models as models_mod

    store = InMemoryQueueStore()
    monkeypatch.setattr(
        factory, "QueueConfig", lambda **kwargs: QueueConfig(**kwargs, db=store)
    )
    monkeypatch.setattr(
        AgentOS, "_get_service_account_verifier", lambda self: callers.verifier
    )
    monkeypatch.setattr(models_mod, "_followers", [])
    monkeypatch.setattr(auth.principals, "get_principal_service", lambda: callers.store)
    app = build(
        agents=[Agent(id="ibmi-agent", name="ibmi-agent")],
        **{**COMPANY, "scheduler": False},
    )
    app.state.internal_service_token = INTERNAL_TOKEN
    for principal in (MEMBER, OTHER):
        callers.headers(principal)
    member = callers.headers(MEMBER)

    with TestClient(app):
        mine = _records(_Company(app, callers, MEMBER), "Mine")["routine"]
        theirs = _records(_Company(app, callers, OTHER), "Theirs")["routine"]
        sink = _sink(app)
        results = _tool_results(
            app,
            member,
            [
                (
                    "turn_off_routine_auto_accept",
                    {"routine_name": "daily", "routine_id": mine["id"]},
                ),
                (
                    "turn_off_routine_auto_accept",
                    {"routine_name": "daily", "routine_id": theirs["id"]},
                ),
                ("pause_schedule", {"schedule": mine["id"]}),
            ],
        )

    assert results[0].startswith("Auto-accept is off"), results
    # Ixora Assistant runs the three calls together.
    assert sorted(_marked(sink)) == sorted(
        [
            (
                "access.allowed",
                "devuser",
                f"PATCH /company/routines/{mine['id']} {ASSISTANT}",
                None,
            ),
            (
                "access.denied",
                "devuser",
                f"PATCH /company/routines/{theirs['id']} {ASSISTANT}",
                "not_owner",
            ),
            (
                "access.allowed",
                "devuser",
                f"POST /company/routines/{mine['id']}/pause {ASSISTANT}",
                None,
            ),
        ]
    )
