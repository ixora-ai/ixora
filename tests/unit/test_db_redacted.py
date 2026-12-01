"""``db.redacted.RedactingPostgresDb``: what reaches agno's writes is masked.

agno's own write methods are replaced by recorders, so these run without
Postgres; ``tests/integration/test_redacted_storage.py`` reads the stored rows.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any

import pytest
from agno.db.postgres import PostgresDb
from agno.models.message import Message
from agno.models.response import ToolExecution
from agno.run.agent import RunInput, RunOutput
from agno.run.base import RunStatus
from agno.session.agent import AgentSession
from agno.session.summary import SessionSummary
from agno.session.workflow import WorkflowSession
from agno.tracing.schemas import Span

from db.redacted import RedactingPostgresDb

pytestmark = pytest.mark.usefixtures("empty_redaction_registry")

CL = "CHGUSRPRF USRPRF(JOE) PASSWORD(Hunter22)"
SQL = "SET ENCRYPTION PASSWORD = 'Hunter33'"
TOKEN = "sk-ant-" + "a" * 30

Calls = dict[str, tuple[Any, ...]]


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> Calls:
    recorded: Calls = {}
    for name in (
        "upsert_session",
        "upsert_sessions",
        "insert_session_if_absent",
        "upsert_run",
        "append_run_to_session_if_absent",
        "update_run_in_session",
        "upsert_tool_result",
        "create_span",
        "create_spans",
        "upsert_learning",
        "update_learning",
    ):

        def record(self: Any, *args: Any, _name: str = name, **kwargs: Any) -> None:
            recorded[_name] = (*args, *kwargs.values())

        monkeypatch.setattr(PostgresDb, name, record)
    return recorded


@pytest.fixture
def db() -> RedactingPostgresDb:
    return RedactingPostgresDb(id="test", db_url="postgresql+psycopg://u:p@h/d")


def _run(status: RunStatus) -> RunOutput:
    return RunOutput(
        run_id="r1",
        agent_id="ibmi-agent",
        status=status,
        input=RunInput(input_content=f"run {CL}"),
        content=f"I ran {SQL}",
        messages=[
            Message(role="user", content=CL),
            Message(role="assistant", content=SQL),
        ],
        tools=[
            ToolExecution(
                tool_name="run_cl", tool_args={"command": CL}, result=f"failed: {CL}"
            )
        ],
    )


def _clean(value: Any) -> bool:
    text = repr(value)
    return "Hunter22" not in text and "Hunter33" not in text


def test_a_finished_run_is_masked(db: RedactingPostgresDb, calls: Calls) -> None:
    run = _run(RunStatus.completed)
    db.upsert_run(run=run, session_id="s1")

    stored = calls["upsert_run"][0]
    assert _clean(stored)
    assert stored["tools"][0]["tool_args"]["command"].endswith("PASSWORD(********)")
    # The caller's object is untouched: the response it returns is its own.
    assert run.tools is not None and run.tools[0].tool_args == {"command": CL}


@pytest.mark.parametrize(
    "status", [RunStatus.pending, RunStatus.running, RunStatus.paused]
)
def test_a_live_run_is_stored_as_is(
    db: RedactingPostgresDb, calls: Calls, status: RunStatus
) -> None:
    db.upsert_run(run=_run(status), session_id="s1")
    db.append_run_to_session_if_absent(session_id="s1", run_dict=_run(status).to_dict())

    assert "Hunter22" in repr(calls["upsert_run"][0])
    assert "Hunter22" in repr(calls["append_run_to_session_if_absent"][1])


def test_run_updates_are_masked_unless_live(
    db: RedactingPostgresDb, calls: Calls
) -> None:
    db.update_run_in_session("s1", "r1", {"status": "COMPLETED", "content": CL})
    assert _clean(calls["update_run_in_session"])

    db.update_run_in_session("s1", "r1", {"status": "PAUSED", "content": CL})
    assert not _clean(calls["update_run_in_session"])


def test_sessions_are_masked(db: RedactingPostgresDb, calls: Calls) -> None:
    session = AgentSession(
        session_id="s1",
        session_data={"session_state": {"last": CL}},
        metadata={"note": SQL},
        summary=SessionSummary(summary=f"The user ran {CL}", topics=[SQL]),
    )

    db.upsert_session(session=session)
    db.upsert_sessions([session])
    db.insert_session_if_absent(session)

    assert _clean(calls["upsert_session"][0])
    assert _clean(calls["upsert_sessions"][0])
    assert _clean(calls["insert_session_if_absent"][0])
    assert calls["upsert_session"][0].session_id == "s1"
    assert session.session_data == {"session_state": {"last": CL}}


def test_a_hostile_session_is_masked_in_linear_time(
    db: RedactingPostgresDb, calls: Calls
) -> None:
    """A member's ``POST /sessions`` state is masked on the event loop."""
    session = AgentSession(
        session_id="s1", session_data={"session_state": {"x": "PWD(" * 10_000}}
    )

    start = time.perf_counter()
    db.upsert_session(session=session)

    assert time.perf_counter() - start < 1.0
    assert calls["upsert_session"][0].session_data == session.session_data


def test_workflow_sessions_are_masked(db: RedactingPostgresDb, calls: Calls) -> None:
    """A workflow session has no summary."""
    session = WorkflowSession(
        session_id="w1",
        workflow_id="order-flow",
        session_data={"session_state": {"last": CL}},
        metadata={"note": SQL},
    )

    db.upsert_session(session=session)

    stored = calls["upsert_session"][0]
    assert isinstance(stored, WorkflowSession)
    assert stored.workflow_id == "order-flow"
    assert _clean(stored)


def test_spans_and_tool_results_are_masked(
    db: RedactingPostgresDb, calls: Calls
) -> None:
    now = datetime.now(UTC)
    span = Span(
        span_id="sp1",
        trace_id="t1",
        parent_span_id=None,
        name="run_cl",
        span_kind="TOOL",
        status_code="ERROR",
        status_message=f"failed: {CL}",
        start_time=now,
        end_time=now,
        duration_ms=1,
        attributes={"tool.parameters": f'{{"command": "{CL}"}}', "input.value": SQL},
        created_at=now,
    )

    db.create_span(span)
    db.create_spans([span])
    db.upsert_tool_result(
        {
            "result_id": "x",
            "namespace": "tool-results/s1",
            "path": "results/r1/x.txt",
            "session_id": "s1",
            "run_id": "r1",
            "tool_call_id": "c1",
            "tool_name": "run_cl",
            "args_hash": "0" * 64,
            "content_type": "text",
            "size_bytes": len(CL),
            "line_count": 1,
            "preview": CL,
            "user_id": "devuser",
            "created_at": 0,
            "expires_at": None,
        }
    )

    assert _clean(calls["create_span"][0])
    assert _clean(calls["create_spans"][0])
    assert _clean(calls["upsert_tool_result"][0])


def test_learnings_are_masked_with_the_scan(
    db: RedactingPostgresDb, calls: Calls
) -> None:
    content = {"facts": [{"content": f"{CL} and {TOKEN}"}]}

    db.upsert_learning(id="l1", learning_type="entity_memory", content=content)
    db.update_learning(id="l1", content=content)

    for name in ("upsert_learning", "update_learning"):
        assert _clean(calls[name])
        assert TOKEN not in repr(calls[name])
