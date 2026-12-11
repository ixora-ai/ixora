"""``db.redacted.RedactingPostgresDb``: what reaches agno's writes is masked.

agno's own write methods are replaced by recorders, so these run without
Postgres; ``tests/integration/test_redacted_storage.py`` reads the stored rows.
"""

from __future__ import annotations

import base64
import time
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from agno.db.postgres import PostgresDb
from agno.models.message import Message
from agno.models.response import ToolExecution
from agno.run.agent import RunInput, RunOutput
from agno.run.base import RunContext, RunStatus
from agno.run.team import TeamRunOutput
from agno.session.agent import AgentSession
from agno.session.summary import SessionSummary
from agno.session.workflow import WorkflowSession
from agno.tracing.schemas import Span
from opentelemetry.sdk.trace import TracerProvider

from agents.tools.ibmi.toolkit import _register_sensitive
from db.redacted import RedactingPostgresDb
from vault import redact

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


def test_an_ended_run_masks_its_offloaded_results_again(
    db: RedactingPostgresDb, calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each terminal save, and none of a live run, masks the run's offloaded
    results again (:func:`db.redacted.mask_results`)."""
    import db.redacted as redacted

    masked: list[tuple[Any, ...]] = []
    monkeypatch.setattr(redacted, "mask_results", lambda *a: masked.append(a[1:]))

    db.upsert_run(run=_run(RunStatus.running), session_id="s1", user_id="u")
    db.update_run_in_session("s1", "r1", {"status": "PAUSED"}, user_id="u")
    assert masked == []

    db.upsert_run(run=_run(RunStatus.completed), session_id="s1", user_id="u")
    db.append_run_to_session_if_absent(
        session_id="s1", run_dict=_run(RunStatus.error).to_dict(), user_id="u"
    )
    db.update_run_in_session("s1", "r1", {"status": "CANCELLED"}, user_id="u")
    assert masked == [("s1", {"r1"}, "u")] * 3

    # A status-only patch with no user: the stored run names its user and the
    # member runs it embeds.
    masked.clear()
    monkeypatch.setattr(db, "_mask_stored_run", lambda _: ("u", {"r1", "m1"}))
    db.update_run_in_session("s1", "r1", {"status": "CANCELLED"})
    assert masked == [("s1", {"r1", "m1"}, "u")]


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


# ---------------------------------------------------------------------------
# What stored data is masked with: never a principal's values (F7)
# ---------------------------------------------------------------------------

# A YAML tool with one ``sensitive: true`` parameter.
SENSITIVE_TOOL = {"parameters": [{"name": "key", "sensitive": True}]}


def _span(trace_id: str, text: str, parent: str | None = "sp0") -> Span:
    now = datetime.now(UTC)
    return Span(
        span_id=uuid4().hex[:16],
        trace_id=trace_id,
        parent_span_id=parent,
        name="run_tool",
        span_kind="TOOL",
        status_code="OK",
        status_message=None,
        start_time=now,
        end_time=now,
        duration_ms=1,
        attributes={"tool.parameters": text, "input.value": text},
        created_at=now,
    )


def _tool_result(run_id: str, text: str) -> dict[str, Any]:
    return {
        "result_id": uuid4().hex,
        "namespace": "tool-results/s9",
        "path": f"results/{run_id}/x.txt",
        "session_id": "s9",
        "run_id": run_id,
        "tool_call_id": "c1",
        "tool_name": "run_tool",
        "args_hash": "0" * 64,
        "content_type": "text",
        "size_bytes": len(text),
        "line_count": 1,
        "preview": text,
        "user_id": "mallory",
        "created_at": 0,
        "expires_at": None,
    }


def _writes(
    db: RedactingPostgresDb,
    calls: Calls,
    text: str,
    run_id: str = "r9",
    trace_id: str = "t9",
) -> dict[str, str]:
    """A member's own session, finished run, run update, tool-result row and
    span, each carrying ``text``: what reached agno's writes, by row."""
    db.upsert_session(
        session=AgentSession(
            session_id="s9",
            user_id="mallory",
            session_data={"session_state": {"guess": text}},
            metadata={"guess": text},
            summary=SessionSummary(summary=text, topics=[text]),
        )
    )
    db.upsert_run(
        run=RunOutput(
            run_id=run_id,
            session_id="s9",
            user_id="mallory",
            status=RunStatus.completed,
            input=RunInput(input_content=text),
            content=text,
        ),
        session_id="s9",
        user_id="mallory",
    )
    db.update_run_in_session(
        "s9",
        run_id,
        {"status": "COMPLETED", "content": text},
        user_id="mallory",
        content_if_absent=text,
        session_data={"session_state": {"guess": text}},
    )
    db.upsert_tool_result(_tool_result(run_id, text))
    db.create_span(_span(trace_id, text))
    # session_id, run_id, fields, expected_attempt, user_id, content_if_absent,
    # session_data (passed on as keywords)
    update = calls["update_run_in_session"]
    return {
        "session": repr(calls["upsert_session"]) + repr(update[6]),
        "run": repr(calls["upsert_run"]) + repr(update[2]) + repr(update[5]),
        "tool_result": repr(calls["upsert_tool_result"]),
        "span": repr(calls["create_span"]),
    }


def _basic(user: str, password: str) -> str:
    return base64.b64encode(f"{user}:{password}".encode()).decode()


@pytest.mark.parametrize(
    "registered",
    [
        # What Vault.put and Vault.reveal register for a person's row: an IBM i
        # password, a personal toolkit header.
        pytest.param(lambda v: redact.register(v, owner=uuid4()), id="vault-value"),
        # What connections/service.py registers next to the password.
        pytest.param(
            lambda v: redact.register(_basic("VICTIM", v), owner=uuid4()),
            id="basic-value",
        ),
        # Another run's sensitive parameter.
        pytest.param(
            lambda v: _register_sensitive(
                SENSITIVE_TOOL,
                {"key": v},
                RunContext(run_id="victim-run", session_id="sv", user_id="victim"),
            ),
            id="another-runs-sensitive-value",
        ),
    ],
)
def test_no_principals_value_masks_a_members_stored_rows(
    db: RedactingPostgresDb, calls: Calls, registered: Any
) -> None:
    """A member writes guesses into their own rows: none comes back masked."""
    secret = f"Pw{uuid4().hex[:8]}"
    registered(secret)
    guesses = f"Spring2026 {secret} {_basic('VICTIM', secret)} Passw0rd!"

    stored = _writes(db, calls, guesses)

    for row, text in stored.items():
        assert secret in text, row
        assert _basic("VICTIM", secret) in text, row
    assert redact.MASK in redact.redact(secret + _basic("VICTIM", secret))


def test_the_database_password_masks_logs_only_and_long_instance_keys_mask_both(
    db: RedactingPostgresDb, calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app import factory

    db_password = f"Db{uuid4().hex[:10]}"
    provider_key = f"key{uuid4().hex}"  # no credential shape
    monkeypatch.setattr(factory.settings.database, "password", db_password)
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", provider_key)
    factory.register_env_secrets()

    stored = _writes(db, calls, f"{db_password} {provider_key}")

    for row, text in stored.items():
        assert db_password in text, row
        assert provider_key not in text, row
    assert redact.redact(db_password) == redact.MASK


def test_a_short_instance_value_masks_logs_only() -> None:
    long, short = f"ik-{uuid4().hex}", f"ik-{uuid4().hex[:8]}"
    redact.register(long, owner=uuid4(), instance=True)
    redact.register(short, owner=uuid4(), instance=True)

    assert long in redact.stored_values()
    assert short not in redact.stored_values()
    assert redact.redact(short) == redact.MASK


def test_a_sensitive_value_masks_its_own_run_and_trace_only(
    db: RedactingPostgresDb, calls: Calls
) -> None:
    secret = f"key-{uuid4().hex[:8]}"
    tracer = TracerProvider().get_tracer("test")
    with tracer.start_as_current_span("run") as span:
        trace_id = format(span.get_span_context().trace_id, "032x")
        _register_sensitive(
            SENSITIVE_TOOL,
            {"key": secret},
            RunContext(run_id="r1", session_id="s9", user_id="mallory"),
        )

    own = _writes(db, calls, f"key={secret}", run_id="r1", trace_id=trace_id)
    other = _writes(db, calls, f"key={secret}", run_id="r2", trace_id="t2")

    for row in ("run", "tool_result", "span"):
        assert secret not in own[row], row
    # A session row embeds no run (agno 3.2.1 writes runs to their own table).
    assert secret in own["session"]
    for row, text in other.items():
        assert secret in text, row
    assert redact.redact(secret) == redact.MASK


def test_without_a_run_a_sensitive_value_masks_logs_only(
    db: RedactingPostgresDb, calls: Calls
) -> None:
    secret = f"key-{uuid4().hex[:8]}"
    _register_sensitive(SENSITIVE_TOOL, {"key": secret}, None)

    stored = _writes(db, calls, secret)

    assert all(secret in text for text in stored.values())
    assert redact.redact(secret) == redact.MASK


def test_a_member_runs_sensitive_value_masks_its_team_run(
    db: RedactingPostgresDb, calls: Calls
) -> None:
    """A member run's final save hands its values to its parent: the team's
    messages carry the member's reply."""
    secret = f"key-{uuid4().hex[:8]}"
    _register_sensitive(
        SENSITIVE_TOOL,
        {"key": secret},
        RunContext(run_id="m1", session_id="s9", user_id="mallory"),
    )

    db.upsert_run(
        run=RunOutput(
            run_id="m1",
            parent_run_id="t1",
            status=RunStatus.completed,
            content=f"used {secret}",
        ),
        session_id="s9",
        user_id="mallory",
    )
    db.upsert_run(
        run=TeamRunOutput(
            run_id="t1", status=RunStatus.completed, content=f"member said {secret}"
        ),
        session_id="s9",
        user_id="mallory",
    )

    assert secret not in repr(calls["upsert_run"])


def test_a_trace_end_drops_its_spans_values_but_not_its_runs(
    db: RedactingPostgresDb, calls: Calls
) -> None:
    """A run's root span is stored when the run pauses or is cancelled, before
    the run's last save: only the spans' values end with the trace."""
    secret = f"key-{uuid4().hex[:8]}"
    tracer = TracerProvider().get_tracer("test")
    with tracer.start_as_current_span("run") as span:
        trace_id = format(span.get_span_context().trace_id, "032x")
        _register_sensitive(
            SENSITIVE_TOOL,
            {"key": secret},
            RunContext(run_id="r3", session_id="s9", user_id="mallory"),
        )
    assert secret in redact.stored_values(trace_id=trace_id)

    db.create_span(_span(trace_id, f"key={secret}", parent=None))  # the root

    assert secret not in repr(calls["create_span"])
    assert secret not in redact.stored_values(trace_id=trace_id)
    assert secret in redact.stored_values(run_ids={"r3"}, user="mallory")


def test_a_service_accounts_values_count_against_its_person() -> None:
    """The run is the account's (``sa:<name>``, as its rows are stored), but the
    value counts against the person it acts for, so accounts do not multiply
    a person's bounds."""
    from auth.context import current_principal
    from auth.principals import Principal

    run_id = str(uuid4())
    token = current_principal.set(
        Principal(uuid4(), "alice", "member", False, via="sa:bot")
    )
    try:
        _register_sensitive(
            SENSITIVE_TOOL,
            {"key": f"key-{uuid4().hex[:8]}"},
            RunContext(run_id=run_id, session_id="s9", user_id="sa:bot"),
        )
    finally:
        current_principal.reset(token)

    assert redact._runs[("sa:bot", run_id)].owner == "alice"


def test_without_auth_a_run_with_no_user_is_the_local_admins(
    db: RedactingPostgresDb, calls: Calls, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Under IXORA_AUTH=none there is one person, so a run with no user still
    masks its stored rows; in token mode it masks the logs only."""
    from config import settings

    secret, run_id = f"key-{uuid4().hex[:8]}", str(uuid4())
    monkeypatch.setattr(settings.auth, "mode", "none")
    _register_sensitive(
        SENSITIVE_TOOL,
        {"key": secret},
        RunContext(run_id=run_id, session_id="s9", user_id=None),
    )
    db.upsert_run(
        run=RunOutput(run_id=run_id, status=RunStatus.completed, content=secret),
        session_id="s9",
    )

    assert secret not in repr(calls["upsert_run"])


def test_an_inactive_submitters_values_count_against_one_shared_bucket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A queued run whose submitter is gone still registers its values, in one
    bucket for every such run."""
    import runtime.resolve

    def inactive() -> None:
        raise runtime.resolve.SubmitterInactive("sa:gone")

    monkeypatch.setattr(runtime.resolve, "acting_principal", inactive)
    run_id = str(uuid4())
    _register_sensitive(
        SENSITIVE_TOOL,
        {"key": f"key-{uuid4().hex[:8]}"},
        RunContext(run_id=run_id, session_id="s9", user_id="sa:gone"),
    )

    assert redact._runs[("sa:gone", run_id)].owner == redact.INACTIVE_OWNER
    assert list(redact._sensitive) == [redact.INACTIVE_OWNER]
