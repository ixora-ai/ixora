"""A password in a CL command or a SQL statement never reaches a stored row.

Drives agno's real ``PostgresDb`` writes (through ``get_postgres_db()``, the
redacting main database) and agno's real span exporter, then reads the rows
back as text.
"""

from __future__ import annotations

import json
import time
from typing import Any
from uuid import uuid4

import pytest
from agno.models.message import Message
from agno.models.response import ToolExecution
from agno.run.agent import RunInput, RunOutput
from agno.run.base import RunStatus
from agno.session.agent import AgentSession
from agno.session.summary import SessionSummary
from agno.session.workflow import WorkflowSession
from agno.tracing.exporter import DatabaseSpanExporter
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from sqlalchemy import text
from sqlalchemy.engine import Engine

CL = "CHGUSRPRF USRPRF(JOE) PASSWORD(Hunter22)"
SQL = "SET ENCRYPTION PASSWORD = 'Hunter33'"


def _stored(engine: Engine, table: str, column: str, key: str, value: str) -> str:
    with engine.connect() as conn:
        rows = conn.execute(
            text(f"SELECT {column}::text FROM ai.{table} WHERE {key} = :v"),
            {"v": value},
        ).scalars()
        return "\n".join(rows)


@pytest.fixture
def agno_db(bound_engine: Engine) -> Any:
    from db import get_postgres_db

    return get_postgres_db()


def test_a_finished_run_and_its_session_are_stored_masked(
    agno_db: Any, bound_engine: Engine
) -> None:
    session_id, run_id = str(uuid4()), str(uuid4())
    run = RunOutput(
        run_id=run_id,
        session_id=session_id,
        agent_id="ibmi-agent",
        status=RunStatus.completed,
        input=RunInput(input_content=f"Please run {CL}"),
        content=f"Done. Next time use {SQL}",
        messages=[
            Message(role="user", content=f"Please run {CL}"),
            Message(role="assistant", content=f"Running {SQL}"),
        ],
        tools=[
            ToolExecution(
                tool_name="run_cl",
                tool_args={"command": CL},
                result=json.dumps({"ok": False, "sql": f"CALL QSYS2.QCMDEXC('{CL}')"}),
            )
        ],
    )
    agno_db.upsert_session(
        session=AgentSession(
            session_id=session_id,
            agent_id="ibmi-agent",
            session_data={"session_state": {"last_command": CL}},
            summary=SessionSummary(summary=f"The user changed a password with {CL}"),
            created_at=int(time.time()),
        )
    )
    agno_db.upsert_run(run=run, session_id=session_id, run_index=0)

    stored = _stored(bound_engine, "agno_runs", "run_data", "run_id", run_id)
    stored += _stored(
        bound_engine, "agno_sessions", "session_data", "session_id", session_id
    )
    stored += _stored(
        bound_engine, "agno_sessions", "summary", "session_id", session_id
    )
    assert "PASSWORD(********)" in stored
    assert "Hunter22" not in stored
    assert "Hunter33" not in stored


def test_a_workflow_session_is_stored_masked(
    agno_db: Any, bound_engine: Engine
) -> None:
    session_id = str(uuid4())
    agno_db.upsert_session(
        session=WorkflowSession(
            session_id=session_id,
            workflow_id="order-flow",
            session_data={"session_state": {"last_command": CL}},
            created_at=int(time.time()),
        )
    )

    stored = _stored(
        bound_engine, "agno_sessions", "session_data", "session_id", session_id
    )
    assert "PASSWORD(********)" in stored
    assert "Hunter22" not in stored


def test_trace_spans_are_stored_masked(agno_db: Any, bound_engine: Engine) -> None:
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(DatabaseSpanExporter(db=agno_db)))
    tracer = provider.get_tracer("test")

    with tracer.start_as_current_span("run_cl") as span:
        span.set_attribute("openinference.span.kind", "TOOL")
        span.set_attribute("tool.name", "run_cl")
        span.set_attribute("tool.parameters", json.dumps({"command": CL}))
        span.set_attribute("input.value", json.dumps({"statement": SQL}))
        span.set_attribute("output.value", f"failed: {CL}")
        trace_id = format(span.get_span_context().trace_id, "032x")
    provider.shutdown()

    stored = _stored(bound_engine, "agno_spans", "attributes", "trace_id", trace_id)
    assert "tool.parameters" in stored
    assert "Hunter22" not in stored
    assert "Hunter33" not in stored
