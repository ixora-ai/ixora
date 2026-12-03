"""Integration tier — the builder's ``DELETE /agents/{id}`` against a real agno PostgresDb.

Proves the #254 contract on agno's own predicate: the builder delete archives
the component (id reserved, ``deleted_at`` set), the cascade disables every
schedule aimed at it in the same transaction, agno's enable-side guard
(``archived_target_refusal`` — the predicate behind ``POST /schedules/{id}/enable``)
refuses to re-arm while the row is archived, and a restore lifts the refusal.

Uses the tier's own agno DB (``agentos_test``); the fixture hard-deletes its
component on teardown, so no schema-level isolation is needed.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from agno.db.base import ComponentType
from agno.db.schemas.scheduler import Schedule, build_run_endpoint
from agno.tools.scheduler import archived_target_refusal
from fastapi import HTTPException

from app.agents_builder_router import _delete_agent_sync


@pytest.fixture
def builder_db(test_engine):  # type: ignore[no-untyped-def]
    """Real agno PostgresDb on the test engine; skip only if Postgres is down.

    Depends on ``test_engine`` so ``get_postgres_db()`` — which the router
    worker calls itself — resolves to the test database, not the live stack.
    """
    from sqlalchemy.exc import OperationalError

    from db import get_postgres_db

    db = get_postgres_db()
    try:
        db.get_component("__builder_probe__")  # cheap reachability probe
    except OperationalError as exc:  # pragma: no cover — infra gate
        pytest.skip(f"Postgres unavailable: {exc}")
    return db


@pytest.fixture
def scheduled_agent(builder_db) -> Iterator[tuple[str, str]]:  # type: ignore[no-untyped-def]
    """A published agent component plus one enabled schedule aimed at its run endpoint."""
    cid = f"itest-del-{uuid.uuid4().hex[:8]}"
    builder_db.create_component_with_config(
        component_id=cid,
        component_type=ComponentType.AGENT,
        name=cid,
        description="",
        config={"name": cid},
        stage="published",
    )
    schedule = Schedule(
        id=str(uuid.uuid4()),
        name=f"{cid}-sched",
        cron_expr="0 0 * * *",
        endpoint=build_run_endpoint("agent", cid),
        payload={"message": "hi"},
        target_type="agent",
        target_id=cid,
    )
    builder_db.create_schedule(schedule.to_dict())
    yield cid, schedule.id
    builder_db.delete_schedule(schedule.id)
    builder_db.delete_component(cid, hard_delete=True)


def test_delete_archives_and_blocks_schedule_reenable_until_restore(
    builder_db, scheduled_agent
) -> None:
    cid, schedule_id = scheduled_agent

    _delete_agent_sync(cid, None)

    # Archived, not gone: the id stays reserved and the plain read hides it.
    assert builder_db.get_component(cid) is None
    archived = builder_db.get_component(cid, include_deleted=True)
    assert archived is not None and archived["deleted_at"] is not None

    # The cascade disabled the schedule in the same transaction ...
    row = builder_db.get_schedule(schedule_id)
    assert row is not None
    assert row["enabled"] is False
    assert row["disabled_reason"] == f"target_archived:agent:{cid}"
    # ... and agno's enable guard now sees the archived target — the row a
    # hard delete removed, which is what let the enable route answer 200.
    assert archived_target_refusal(builder_db, Schedule.from_dict(row)) == (
        "agent",
        cid,
    )

    # A second delete is a 404, exactly like agno's own route.
    with pytest.raises(HTTPException) as excinfo:
        _delete_agent_sync(cid, None)
    assert excinfo.value.status_code == 404

    # Restore lifts the refusal, so the schedule can be re-enabled again.
    assert builder_db.restore_component(cid) is True
    restored_row = builder_db.get_schedule(schedule_id)
    assert restored_row is not None
    assert archived_target_refusal(builder_db, Schedule.from_dict(restored_row)) is None


def test_a_team_id_is_not_an_agent_here(builder_db) -> None:  # type: ignore[no-untyped-def]
    """F42: agents:delete archives agents only; the owner's own team is 404
    and stays live (it is archived through DELETE /components/{id})."""
    tid = f"itest-team-{uuid.uuid4().hex[:8]}"
    builder_db.create_component_with_config(
        component_id=tid,
        component_type=ComponentType.TEAM,
        name=tid,
        config={"name": tid},
        stage="published",
        user_id="bob",
    )
    try:
        with pytest.raises(HTTPException) as excinfo:
            _delete_agent_sync(tid, "bob")
        assert excinfo.value.status_code == 404
        assert builder_db.get_component(tid) is not None
    finally:
        builder_db.delete_component(tid, hard_delete=True)


def test_anothers_draft_team_neither_blocks_nor_shows(builder_db) -> None:  # type: ignore[no-untyped-def]
    """F41: eve's private draft team pinning alice's published agent does not
    block alice's archive here, as on agno's DELETE /components/{id}, so its
    id never reaches alice in a 409."""
    suffix = uuid.uuid4().hex[:8]
    aid, tid = f"itest-agent-{suffix}", f"itest-eve-draft-{suffix}"
    builder_db.create_component_with_config(
        component_id=aid,
        component_type=ComponentType.AGENT,
        name=aid,
        config={"name": aid},
        stage="published",
        user_id="alice",
    )
    builder_db.create_component_with_config(
        component_id=tid,
        component_type=ComponentType.TEAM,
        name=tid,
        config={"name": tid},
        user_id="eve",
        links=[
            {
                "link_kind": "member",
                "link_key": aid,
                "child_component_id": aid,
                "child_version": 1,
                "position": 0,
            }
        ],
    )
    try:
        _delete_agent_sync(aid, "alice")
        archived = builder_db.get_component(aid, include_deleted=True)
        assert archived is not None and archived["deleted_at"] is not None
    finally:
        builder_db.delete_component(tid, hard_delete=True)
        builder_db.delete_component(aid, hard_delete=True)
