"""F7/F19 review (attacker lens): the run-scoped registry trusts ids it does
not own.

``vault.redact._runs`` keys a sensitive value by the bare run id (and the
trace id), with no principal. agno takes a run's id from the caller's
``run_id`` form field (``tests/http/test_f7_adversary_http.py``). Each test
asserts the invariant: a stored row changes only through value-free rules,
long instance values, or values from that same run.
"""

from __future__ import annotations

from collections import OrderedDict
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from agno.db.postgres import PostgresDb
from agno.models.response import ToolExecution
from agno.run.agent import RunInput, RunOutput
from agno.run.base import RunContext, RunStatus
from agno.tracing.schemas import Span
from opentelemetry.sdk.trace import TracerProvider

from agents.tools.ibmi.toolkit import _register_sensitive
from db.redacted import RedactingPostgresDb
from vault import redact

SENSITIVE_TOOL = {"parameters": [{"name": "key", "sensitive": True}]}
Calls = dict[str, list[tuple[Any, ...]]]


@pytest.fixture(autouse=True)
def fresh_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(redact, "_runs", OrderedDict())


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> Calls:
    recorded: Calls = {}
    for name in ("upsert_run", "create_span", "create_spans"):

        def record(self: Any, *args: Any, _name: str = name, **kwargs: Any) -> None:
            recorded.setdefault(_name, []).append((*args, *kwargs.values()))

        monkeypatch.setattr(PostgresDb, name, record)
    return recorded


@pytest.fixture
def db() -> RedactingPostgresDb:
    return RedactingPostgresDb(id="test", db_url="postgresql+psycopg://u:p@h/d")


def _tracer() -> Any:
    return TracerProvider().get_tracer("review")


def _root_span(trace_id: str) -> Span:
    now = datetime.now(UTC)
    return Span(
        span_id=uuid4().hex[:16],
        trace_id=trace_id,
        parent_span_id=None,
        name="Agent.arun",
        span_kind="INTERNAL",
        status_code="OK",
        status_message=None,
        start_time=now,
        end_time=now,
        duration_ms=1,
        attributes={},
        created_at=now,
    )


def _finished(run_id: str, user: str, text: str) -> RunOutput:
    return RunOutput(
        run_id=run_id,
        session_id=f"s-{user}",
        user_id=user,
        status=RunStatus.completed,
        input=RunInput(input_content=text),
        content=text,
        tools=[ToolExecution(tool_name="set_key", tool_args={"key": text})],
    )


def _victim_registers(secret: str, run_id: str) -> None:
    """The victim's run calls a ``sensitive: true`` tool (for example a Company
    Task run, whose id every member can list)."""
    with _tracer().start_as_current_span("victim run"):
        _register_sensitive(
            SENSITIVE_TOOL,
            {"key": secret},
            RunContext(run_id=run_id, session_id="s-victim", user_id="victim"),
        )


# ---------------------------------------------------------------------------
# 1. Run-id collision: the oracle is back
# ---------------------------------------------------------------------------


def test_a_chosen_run_id_does_not_mask_a_members_row_with_another_users_value(
    db: RedactingPostgresDb, calls: Calls
) -> None:
    """Mallory posts her own run with ``run_id`` = the victim's open run. Her
    finished row (guesses as input) is masked with the victim's sensitive
    value: a masked guess confirms it."""
    secret, victims_run = f"Pw{uuid4().hex[:8]}", str(uuid4())
    _victim_registers(secret, victims_run)

    guesses = f"Spring2026 {secret} Passw0rd!"
    db.upsert_run(
        run=_finished(victims_run, "mallory", guesses),
        session_id="s-mallory",
        user_id="mallory",
    )

    assert secret in repr(calls["upsert_run"][-1])


# ---------------------------------------------------------------------------
# 2. Run-id collision: a member's values change another user's stored run
# ---------------------------------------------------------------------------


def test_a_members_sensitive_value_does_not_mask_another_users_run(
    db: RedactingPostgresDb, calls: Calls
) -> None:
    """Mallory's run, posted with the victim's run id, calls her own
    sensitive tool with ``SELECT``. The victim's final save is masked with it."""
    victims_run = str(uuid4())
    with _tracer().start_as_current_span("mallory run"):
        _register_sensitive(
            SENSITIVE_TOOL,
            {"key": "SELECT"},
            RunContext(run_id=victims_run, session_id="s-mallory", user_id="mallory"),
        )

    db.upsert_run(
        run=_finished(victims_run, "victim", "SELECT * FROM ORDERS"),
        session_id="s-victim",
        user_id="victim",
    )

    assert "SELECT * FROM ORDERS" in repr(calls["upsert_run"][-1])


def test_a_member_team_run_does_not_hand_its_values_to_another_users_run(
    db: RedactingPostgresDb, calls: Calls
) -> None:
    """Same collision through ``adopt``: mallory's team run takes the victim's
    run id, so agno sets ``parent_run_id`` = that id on her member runs."""
    victims_run, member_run = str(uuid4()), str(uuid4())
    with _tracer().start_as_current_span("mallory team"):
        _register_sensitive(
            SENSITIVE_TOOL,
            {"key": "ORDERS"},
            RunContext(run_id=member_run, session_id="s-mallory", user_id="mallory"),
        )
    member = _finished(member_run, "mallory", "ok")
    member.parent_run_id = victims_run
    db.upsert_run(run=member, session_id="s-mallory", user_id="mallory")

    db.upsert_run(
        run=_finished(victims_run, "victim", "SELECT * FROM ORDERS"),
        session_id="s-victim",
        user_id="victim",
    )

    assert "SELECT * FROM ORDERS" in repr(calls["upsert_run"][-1])


# ---------------------------------------------------------------------------
# 3. Run-id collision: a member strips another user's open run
# ---------------------------------------------------------------------------


def test_a_member_cannot_drop_another_users_open_run_values(
    db: RedactingPostgresDb, calls: Calls
) -> None:
    """``_add_run_values`` re-tags the entry with the registering trace. When
    mallory's trace ends, the victim's values go with it, before the
    victim's final save."""
    secret, victims_run = f"Pw{uuid4().hex[:8]}", str(uuid4())
    _victim_registers(secret, victims_run)
    with _tracer().start_as_current_span("mallory run") as span:
        mallorys_trace = format(span.get_span_context().trace_id, "032x")
        _register_sensitive(
            SENSITIVE_TOOL,
            {"key": f"m-{uuid4().hex[:8]}"},
            RunContext(run_id=victims_run, session_id="s-mallory", user_id="mallory"),
        )
    db.create_span(_root_span(mallorys_trace))  # mallory's run ends

    db.upsert_run(
        run=_finished(victims_run, "victim", f"used {secret}"),
        session_id="s-victim",
        user_id="victim",
    )

    assert secret not in repr(calls["upsert_run"][-1])


# ---------------------------------------------------------------------------
# 4. The 256-entry registry is one global FIFO
# ---------------------------------------------------------------------------


def test_other_users_runs_do_not_evict_an_open_runs_values(
    db: RedactingPostgresDb, calls: Calls
) -> None:
    """128 of mallory's runs (each a run key and a trace key) push the
    victim's open run out; its final save stores the value in clear."""
    secret, victims_run = f"Pw{uuid4().hex[:8]}", str(uuid4())
    _victim_registers(secret, victims_run)
    for _ in range(redact.OPEN_RUNS // 2):
        redact.register_sensitive(
            f"m-{uuid4().hex[:8]}",
            principal="mallory",
            run_id=str(uuid4()),
            trace_id=uuid4().hex,
        )

    db.upsert_run(
        run=_finished(victims_run, "victim", f"used {secret}"),
        session_id="s-victim",
        user_id="victim",
    )

    assert secret not in repr(calls["upsert_run"][-1])


# ---------------------------------------------------------------------------
# 5. Continue after an approval: the pause ends the first trace
# ---------------------------------------------------------------------------


def test_a_paused_runs_earlier_values_still_mask_its_final_row(
    db: RedactingPostgresDb, calls: Calls
) -> None:
    """A run calls a sensitive tool, then a confirmation-gated one, and
    pauses: ``arun`` returns, its root span is stored, ``end_trace`` drops the
    run's values. The continued run (new request, new trace) saves the
    finished row, which still holds the first call's arguments."""
    secret, run_id = f"Pw{uuid4().hex[:8]}", str(uuid4())
    with _tracer().start_as_current_span("first leg") as span:
        first_trace = format(span.get_span_context().trace_id, "032x")
        _register_sensitive(
            SENSITIVE_TOOL,
            {"key": secret},
            RunContext(run_id=run_id, session_id="s-alice", user_id="alice"),
        )
    db.create_span(_root_span(first_trace))  # the run pauses

    with _tracer().start_as_current_span("continued leg"):
        db.upsert_run(
            run=_finished(run_id, "alice", f"used {secret}"),
            session_id="s-alice",
            user_id="alice",
        )

    assert secret not in repr(calls["upsert_run"][-1])
