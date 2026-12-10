"""A run's override row (``ixora.run_overrides``) on Postgres: written once,
read back, deleted with its agent, and with the person who asked."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import delete, select
from sqlalchemy.engine import Engine

import runtime.override as override_mod
from auth.principals import Principal
from db.tables import principals, run_overrides
from tests.integration.conftest import add_principal


@pytest.fixture
def devuser(bound_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> Principal:
    monkeypatch.setattr(override_mod, "get_engine", lambda: bound_engine)
    monkeypatch.setattr(override_mod, "_cache", override_mod._Cache(16))
    person = Principal(uuid4(), "devuser", "member", False)
    with bound_engine.begin() as conn:
        add_principal(conn, person.id, person.name, "member")
    return person


def test_a_row_is_written_once_and_read_back(
    devuser: Principal, bound_engine: Engine
) -> None:
    first, second = uuid4(), uuid4()
    assert override_mod.stored_overrides("run-1") is None  # absence is cached
    override_mod.record(
        "run-1", override_mod.RunRoute("sales", {"system": first}, devuser)
    )
    override_mod.record(
        "run-1", override_mod.RunRoute("sales", {"system": second}, devuser)
    )
    assert override_mod.stored_overrides("run-1") == {"system": first}
    assert override_mod.run_overrides("sales", "run-1", marked=True) == {
        "system": first
    }
    assert override_mod.run_overrides("other", "run-1", marked=False) is None
    with pytest.raises(override_mod.OverrideConnectionGone):
        override_mod.run_overrides("other", "run-1", marked=True)


def test_the_rows_go_with_their_agent_and_their_caller(
    devuser: Principal, bound_engine: Engine
) -> None:
    for run_id, agent_id in (("r1", "sales"), ("r2", "sales"), ("r3", "support")):
        override_mod.record(
            run_id, override_mod.RunRoute(agent_id, {"system": uuid4()}, devuser)
        )
    override_mod.forget_agent("sales")
    assert override_mod.stored_overrides("r1") is None
    with bound_engine.connect() as conn:
        assert list(conn.execute(select(run_overrides.c.run_id)).scalars()) == ["r3"]
    with bound_engine.begin() as conn:
        conn.execute(delete(principals).where(principals.c.id == devuser.id))
    with bound_engine.connect() as conn:
        assert list(conn.execute(select(run_overrides.c.run_id)).scalars()) == []
