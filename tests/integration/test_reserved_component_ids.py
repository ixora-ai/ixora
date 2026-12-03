"""``app._boot.warn_reserved_component_ids`` against agno's component table.

agno 3.2's collision check (``_raise_if_manager_catalog_collision``, run when
the managers are enabled) reads archived rows too, and ``DELETE
/components/{id}`` only archives. The boot warning must name an archived row,
and the removal it advises must clear agno's check. The rows live in a schema
of their own, dropped afterwards.
"""

from __future__ import annotations

from collections.abc import Iterator
from uuid import uuid4

import pytest
from agno.db.base import ComponentType
from agno.db.postgres import PostgresDb
from agno.registry._reserved import _raise_if_manager_catalog_collision
from sqlalchemy import text
from sqlalchemy.engine import Engine

import app._boot as boot_module


@pytest.fixture
def db(test_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> Iterator[PostgresDb]:
    schema = f"reserved_{uuid4().hex[:8]}"
    db = PostgresDb(db_engine=test_engine, db_schema=schema)
    monkeypatch.setattr(boot_module, "get_postgres_db", lambda: db)
    try:
        yield db
    finally:
        with test_engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    caplog.clear()
    boot_module.warn_reserved_component_ids()
    return [r.getMessage() for r in caplog.records]


def test_an_archived_component_is_named_until_it_is_hard_deleted(
    db: PostgresDb, caplog: pytest.LogCaptureFixture
) -> None:
    db.create_component_with_config(
        "superagent",
        ComponentType.TEAM,
        "superagent",
        {"id": "superagent", "members": []},
    )
    [live] = _warnings(caplog)
    assert live.startswith("Stored team 'superagent' (live) uses an id agno reserves")

    db.delete_component("superagent")  # what DELETE /components/{id} does

    [archived] = _warnings(caplog)
    assert archived.startswith("Stored team 'superagent' (archived)")
    with pytest.raises(ValueError, match="'superagent' is now reserved"):
        _raise_if_manager_catalog_collision(db)

    # The removal the warning advises.
    assert db.delete_component("superagent", hard_delete=True)

    assert _warnings(caplog) == []
    _raise_if_manager_catalog_collision(db)
