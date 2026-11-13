"""The pure checks of ``app.assistant_approvals``: which paused runs Ixora
Assistant may pass a confirmation through to, and whether the calls it shows
are the calls the run waits on."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from agno.models.response import ToolExecution
from agno.run.requirement import RunRequirement

from app.assistant_approvals import (
    Refused,
    pending_calls,
    pending_confirmations,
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
