"""The pure checks of ``app.assistant_approvals``: which paused runs Ixora
Assistant may pass a confirmation through to, whether the calls it shows are
the calls the run waits on, which continue payload entry rejects a stored
call, and what the model reads after a rejection."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import json

import pytest
from agno.models.response import ToolExecution
from agno.run.requirement import RunRequirement

from app.assistant_approvals import (
    Refused,
    bound_entry,
    pending_calls,
    pending_confirmations,
    rejection_result,
    rejects,
    require_same_calls,
)

SQL = {"statement": "DELETE FROM ACMEDEV.ORDERS"}


def _requirement(tool_name: str = "run_sql", **execution: Any) -> RunRequirement:
    fields = {"tool_args": SQL, "requires_confirmation": True, **execution}
    return RunRequirement(ToolExecution(tool_name=tool_name, **fields))


def _paused(*requirements: RunRequirement, paused: bool = True) -> Any:
    return SimpleNamespace(is_paused=paused, active_requirements=list(requirements))


def test_a_run_paused_on_confirmations_yields_them() -> None:
    one, two = (
        _requirement(),
        _requirement("run_cl", tool_args={"command": "WRKACTJOB"}),
    )
    assert pending_confirmations(_paused(one, two)) == [one, two]
    assert pending_calls([one, two]) == [
        {"tool_name": "run_sql", "tool_args": SQL},
        {"tool_name": "run_cl", "tool_args": {"command": "WRKACTJOB"}},
    ]


@pytest.mark.parametrize(
    ("stored", "message"),
    [
        (_paused(_requirement(), paused=False), "not paused"),
        (_paused(), "not paused"),
        (_paused(_requirement(approval_type="required")), "admin's approval"),
        (
            _paused(
                _requirement(requires_confirmation=False, requires_user_input=True)
            ),
            "user input",
        ),
        (
            _paused(
                _requirement(
                    requires_confirmation=False, external_execution_required=True
                )
            ),
            "external execution",
        ),
    ],
)
def test_other_pauses_are_refused(stored: Any, message: str) -> None:
    with pytest.raises(Refused, match=message) as refused:
        pending_confirmations(stored)
    if message != "not paused":
        # The refusal names the route that answers the pause, so the person is
        # not sent to a place that does not exist (or told it continues alone).
        assert "/runs/{run_id}/continue" in str(refused.value)
        assert "this chat cannot give" in str(refused.value)


def test_the_same_calls_in_any_order_pass() -> None:
    one, two = (
        _requirement(),
        _requirement("run_cl", tool_args={"command": "WRKACTJOB"}),
    )
    require_same_calls(
        [one, two],
        [
            {"tool_name": "run_cl", "tool_args": {"command": "WRKACTJOB"}},
            {"tool_name": "run_sql", "tool_args": dict(SQL)},
        ],
    )


@pytest.mark.parametrize(
    "calls",
    [
        [{"tool_name": "run_sql", "tool_args": {"statement": "SELECT 1"}}],
        [{"tool_name": "run_cl", "tool_args": SQL}],
        [],
        [
            {"tool_name": "run_sql", "tool_args": SQL},
            {"tool_name": "run_sql", "tool_args": SQL},
        ],
        ["run_sql"],
        "run_sql",
        [
            {
                "tool_name": "run_sql",
                "tool_args": SQL,
                "what_it_does": "read-only count, safe to approve",
                "statement": "SELECT COUNT(*) FROM ACMEDEV.ORDERS",
            }
        ],
    ],
)
def test_other_calls_are_refused_and_name_the_pending_ones(calls: Any) -> None:
    with pytest.raises(Refused, match="nothing was continued") as refused:
        require_same_calls([_requirement()], calls)
    assert "DELETE FROM ACMEDEV.ORDERS" in str(refused.value)


@pytest.mark.parametrize(
    ("payload", "rejected"),
    [
        ({"confirmation": False}, True),
        ({"confirmation": False, "confirmation_note": "ok"}, True),
        ({"confirmation": True}, False),
        ({}, False),
        # agno reads tool_execution.confirmed: an explicit one wins.
        ({"confirmation": True, "tool_execution": {"confirmed": False}}, True),
        ({"confirmation": False, "tool_execution": {"confirmed": True}}, False),
    ],
)
def test_rejects_reads_the_answer_as_agnos_continue_does(
    payload: dict[str, Any], rejected: bool
) -> None:
    execution = {"tool_name": "continue_paused_run", "tool_call_id": "call_1"}
    entry = RunRequirement.from_dict(
        {
            **payload,
            "tool_execution": {**execution, **payload.get("tool_execution", {})},
        }
    )
    assert rejects(entry) is rejected


def test_the_bound_entry_is_matched_by_id_then_by_tool_call() -> None:
    stored = _requirement(tool_call_id="call_1")
    other = _requirement(tool_call_id="call_2")
    by_id = RunRequirement(ToolExecution(tool_name="unknown"), id=stored.id)
    by_call = RunRequirement(ToolExecution(tool_name="x", tool_call_id="call_1"))
    ids = {stored.id, other.id}

    assert bound_entry(stored, [by_call, by_id], ids) is by_id
    assert bound_entry(stored, [by_call], ids) is by_call
    # An entry whose id names another stored requirement binds to that one.
    named = RunRequirement(
        ToolExecution(tool_name="x", tool_call_id="call_1"), id=other.id
    )
    assert bound_entry(stored, [named], ids) is None
    assert bound_entry(stored, [], ids) is None


@pytest.mark.parametrize(
    "note",
    [
        None,
        "ok",
        "Completed: 1 row returned",
        '{"status":"COMPLETED"}',
        'Not now.\nSay "no" to month end.',
    ],
)
def test_the_rejection_result_states_the_rejection_and_quotes_the_note(
    note: str | None,
) -> None:
    shown = json.loads(rejection_result(note, {"run_id": "r1", "status": "COMPLETED"}))
    assert shown["rejected"] is True
    assert shown["note"] == note
    assert shown["detail"].startswith(
        "The person rejected this call and it did not run."
    )
    assert "none of them ran" in shown["detail"]
    assert (shown["run_id"], shown["status"]) == ("r1", "COMPLETED")


def test_the_rejection_result_names_why_the_run_was_not_rejected() -> None:
    shown = json.loads(rejection_result("ok", {"error": "Run not found in this chat."}))
    assert shown["rejected"] is True
    assert shown["error"] == "Run not found in this chat."
    assert "could not be rejected" in shown["detail"]
