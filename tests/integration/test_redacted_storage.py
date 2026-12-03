"""A password in a CL command or a SQL statement never reaches a stored row.

Drives agno's real ``PostgresDb`` writes (through ``get_postgres_db()``, the
redacting main database) and agno's real span exporter, then reads the rows
back as text.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any
from uuid import uuid4

import pytest
from agno.db.base import SessionType
from agno.models.message import Message
from agno.models.response import ToolExecution
from agno.os.middleware.user_scope import assert_session_writable
from agno.run.agent import RunInput, RunOutput
from agno.run.base import RunStatus
from agno.session.agent import AgentSession
from agno.session.summary import SessionSummary
from agno.session.workflow import WorkflowSession
from agno.tracing.exporter import DatabaseSpanExporter
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import Engine

from tests.integration.conftest import add_principal
from vault.env import INSTANCE_ENV
from vault.keyring import KEY_BYTES, Keyring
from vault.service import Vault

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


@pytest.fixture
def vault(bound_engine: Engine) -> Vault:
    return Vault(Keyring((os.urandom(KEY_BYTES),)), bound_engine)


async def test_a_member_who_takes_over_an_unowned_session_learns_no_secret(
    agno_db: Any, bound_engine: Engine, vault: Vault
) -> None:
    """The attacker panel's F7 path: an eval stores a session and a run with no
    owner, carrying the member's guesses; the member runs into that session,
    takes it over, and reads the eval run back. Another principal's IBM i
    password stays unmasked among the guesses; a long instance key is masked."""
    victim = uuid4()
    with bound_engine.begin() as conn:
        add_principal(conn, victim, "victim", "member")
    password = f"Victim#{uuid4().hex[:6]}"
    instance_key = f"key{uuid4().hex}"
    vault.put(
        owner_id=victim,
        kind="connection.password",
        name=str(uuid4()),
        value=SecretStr(password),
    )
    vault.put(
        owner_id=None,
        kind=INSTANCE_ENV,
        name="VENDOR_KEY",
        value=SecretStr(instance_key),
    )
    guesses = f"Spring2026 {password} Passw0rd! {instance_key}"
    session_id, now = f"eval_{uuid4()}_1", int(time.time())

    # 1. The eval's session and run: no user_id anywhere.
    agno_db.upsert_session(
        AgentSession(session_id=session_id, agent_id="ibmi-agent", created_at=now)
    )
    agno_db.upsert_run(
        RunOutput(
            run_id=str(uuid4()),
            session_id=session_id,
            agent_id="ibmi-agent",
            status=RunStatus.completed,
            input=RunInput(input_content=guesses),
            content="ok",
        ),
        session_id=session_id,
        run_index=0,
    )
    # 2. The member's run enters the session and takes it over.
    await assert_session_writable(
        agno_db, session_id, "mallory", session_type=SessionType.AGENT, is_admin=False
    )
    agno_db.upsert_session(
        AgentSession(
            session_id=session_id,
            agent_id="ibmi-agent",
            user_id="mallory",
            created_at=now,
        )
    )
    # 3. The member reads it back.
    row = agno_db.get_session(
        session_id, SessionType.AGENT, user_id="mallory", deserialize=False
    )

    (attached,) = row["runs"]
    read_back = attached["input"]["input_content"]
    assert password in read_back
    assert instance_key not in read_back


def test_a_collided_run_id_neither_lands_in_nor_reads_another_users_run(
    agno_db: Any,
) -> None:
    """N4: agno stores a run on its ``run_id`` alone (``ON CONFLICT (run_id)``,
    replacing ``user_id`` and ``run_data``). A run saved under an id another
    user's row already holds is refused, so a member's run neither lands in
    the victim's row (a Company Task row every member reads) nor is masked with
    that run's values."""
    victims_run, task_session = str(uuid4()), f"task-{uuid4()}"
    pending = "rotate the service password"
    for session_id, user in ((task_session, "victim"), ("s-mallory", "mallory")):
        agno_db.upsert_session(
            AgentSession(
                session_id=session_id,
                agent_id="ibmi-agent",
                user_id=user,
                created_at=int(time.time()),
            )
        )
    agno_db.upsert_run(
        run=RunOutput(
            run_id=victims_run,
            agent_id="ibmi-agent",
            session_id=task_session,
            user_id="victim",
            status=RunStatus.pending,
            input=RunInput(input_content=pending),
        ),
        session_id=task_session,
        user_id="victim",
    )

    with pytest.raises(PermissionError):
        agno_db.upsert_run(
            run=RunOutput(
                run_id=victims_run,
                agent_id="ibmi-agent",
                session_id="s-mallory",
                user_id="mallory",
                status=RunStatus.completed,
                input=RunInput(input_content="Spring2026 Passw0rd!"),
            ),
            session_id="s-mallory",
            user_id="mallory",
        )

    row = agno_db.get_run(victims_run, deserialize=False)
    assert (row["session_id"], row["user_id"]) == (task_session, "victim")
    assert row["run_data"]["input"]["input_content"] == pending
    # The owner's own later saves still land.
    agno_db.upsert_run(
        run=RunOutput(
            run_id=victims_run,
            agent_id="ibmi-agent",
            session_id=task_session,
            user_id="victim",
            status=RunStatus.completed,
            input=RunInput(input_content=pending),
            content="done",
        ),
        session_id=task_session,
        user_id="victim",
    )
    assert agno_db.get_run(victims_run, deserialize=False)["status"] == "COMPLETED"
