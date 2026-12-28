"""The audit sink: what ixora stores of agno's decision events.

``IxoraAuditSink`` sits on agno's database sink (here on a throwaway SQLite
database, read back through agno's own reads): it drops the rows ixora's
middleware writes instead, stores no scopes for an allowed request, and puts a
denial's reason in the target. Change events pass through untouched.
"""

from __future__ import annotations

import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from agno.db.sqlite import SqliteDb
from agno.os.authz.audit import AuditEvent

from auth.audit import ANY_CALLER, IxoraAuditSink, audit_sink


@pytest.fixture
def sink(tmp_path: Path) -> IxoraAuditSink:
    return IxoraAuditSink(db=SqliteDb(db_file=str(tmp_path / "audit.db")))


def _decision(action: str = "access.allowed", **metadata: Any) -> AuditEvent:
    return AuditEvent(
        action=action,
        actor="alice",
        target="GET /connections",
        timestamp=int(time.time()),
        metadata={
            "required": ["connections:read"],
            "token": "jti-1",
            "scopes": ["connections:read", "agents:read"],
            **metadata,
        },
    )


def _decisions(sink: IxoraAuditSink) -> list[dict[str, Any]]:
    return sink.read_decisions()


def test_it_drops_the_row_for_a_route_agno_maps_to_no_scope(
    sink: IxoraAuditSink,
) -> None:
    """The caller middleware records those requests, once each."""
    sink.record(_decision(required=[], reason="no_scopes_required"))

    assert _decisions(sink) == []


def test_it_drops_agnos_row_for_a_service_account_on_a_route_with_no_scope(
    sink: IxoraAuditSink,
) -> None:
    """agno gives that row no reason; ixora's own is marked and kept, and so is
    agno's row for a route it maps to a scope."""
    account = replace(_decision(required=[]), actor="sa:ci")
    sink.record(account)
    assert _decisions(sink) == []

    sink.record(replace(account, metadata={**account.metadata, "reason": ANY_CALLER}))
    sink.record(replace(_decision(), actor="sa:ci"))
    assert sorted(row["metadata"]["required"] for row in _decisions(sink)) == [
        [],
        ["connections:read"],
    ]


def test_an_allowed_row_keeps_what_the_route_required_and_stores_no_scopes(
    sink: IxoraAuditSink,
) -> None:
    sink.record(_decision())

    [row] = _decisions(sink)
    assert row["action"] == "access.allowed"
    assert row["actor"] == "alice"
    assert row["target"] == "GET /connections"
    assert row["metadata"] == {
        "required": ["connections:read"],
        "token": "jti-1",
        "scopes": None,
    }


def test_a_denied_row_carries_its_reason_in_the_target_and_keeps_its_scopes(
    sink: IxoraAuditSink,
) -> None:
    sink.record(_decision("access.denied", reason="session_stale"))

    [row] = _decisions(sink)
    assert row["action"] == "access.denied"
    assert row["target"] == "GET /connections (session_stale)"
    assert row["metadata"]["scopes"] == ["connections:read", "agents:read"]
    assert sink.count_decisions(search="session_stale") == 1


def test_a_denied_row_without_a_reason_keeps_its_target(sink: IxoraAuditSink) -> None:
    sink.record(_decision("access.denied"))

    [row] = _decisions(sink)
    assert row["target"] == "GET /connections"


def test_a_change_event_is_stored_as_it_is(sink: IxoraAuditSink) -> None:
    sink.record(
        AuditEvent(
            action="user.assigned",
            actor="admin",
            target="devuser",
            before=[],
            after=["role:member"],
            timestamp=int(time.time()),
        )
    )

    [row] = sink.read()
    assert (row["actor"], row["action"], row["target"]) == (
        "admin",
        "user.assigned",
        "devuser",
    )
    assert (row["before"], row["after"]) == ([], ["role:member"])
    assert _decisions(sink) == []


def test_shaping_twice_changes_nothing_more(sink: IxoraAuditSink) -> None:
    """agno's sync path on an async database hands the event to ``arecord``
    again: the reason must not be appended a second time."""
    event = _decision("access.denied", reason="insufficient_scope")

    sink.record(event)
    sink.record(event)

    assert [row["target"] for row in _decisions(sink)] == [
        "GET /connections (insufficient_scope)"
    ] * 2


@pytest.mark.asyncio
async def test_the_async_path_applies_the_same_rules(sink: IxoraAuditSink) -> None:
    await sink.arecord(_decision(required=[], reason="no_scopes_required"))
    await sink.arecord(_decision())
    await sink.arecord(_decision("access.denied", reason="session_stale"))

    rows = await sink.aread_decisions(sort_by="action", order="asc")
    assert [
        (row["action"], row["target"], row["metadata"]["scopes"]) for row in rows
    ] == [
        ("access.allowed", "GET /connections", None),
        (
            "access.denied",
            "GET /connections (session_stale)",
            ["connections:read", "agents:read"],
        ),
    ]


def test_the_process_sink_is_this_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import auth.audit

    db = SqliteDb(db_file=str(tmp_path / "audit.db"))
    monkeypatch.setattr(auth.audit, "get_postgres_db", lambda: db)
    audit_sink.cache_clear()
    try:
        assert isinstance(audit_sink(), IxoraAuditSink)
        assert audit_sink() is audit_sink()
    finally:
        audit_sink.cache_clear()
