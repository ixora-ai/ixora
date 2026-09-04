"""Unit coverage for ``db.session.get_postgres_db``'s memoization.

agno's ``Registry.add_db`` dedupes databases by ``id`` and warns about every
*distinct* instance that shares one. At boot the registry collects the main db
from ``create_db_entries()``, then AgentOS adds its own ``db``, the ``db`` of
every agent, team and workflow it walks, and each knowledge base's
``contents_db``. Unless those are the very same objects, every one of them
logs ``Registry: multiple distinct databases share id 'agentos-db'`` (#249).

No database is touched: ``PostgresDb`` only binds a session factory to the
(lazy) engine at construction.
"""

from __future__ import annotations

import pytest
from agno.registry import Registry

from db.session import DB_ID, get_postgres_db


def test_main_db_is_one_instance() -> None:
    db = get_postgres_db()

    assert db is get_postgres_db()
    assert db.id == DB_ID


def test_contents_db_is_one_instance_per_table() -> None:
    a = get_postgres_db(contents_table="a_contents")
    b = get_postgres_db(contents_table="b_contents")

    assert a is get_postgres_db(contents_table="a_contents")
    assert a is not b
    assert a is not get_postgres_db()
    assert a.knowledge_table_name == "a_contents"
    # Distinct wrappers need distinct ids, or the registry keeps only the first.
    assert len({get_postgres_db().id, a.id, b.id}) == 3


def test_registry_receives_one_db_per_id_and_never_warns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Replay the boot-time ``add_db`` sequence against a real ``Registry``."""
    import agno.registry.registry as registry_mod

    from agents.base import agent_db
    from registry.databases import create_db_entries

    warnings: list[str] = []
    monkeypatch.setattr(registry_mod, "log_warning", warnings.append)

    registry = Registry(dbs=create_db_entries())
    registry.add_db(get_postgres_db())  # AgentOS(db=...)
    for _component in range(3):  # every agent, team and workflow
        registry.add_db(agent_db)
    for table in ("a_contents", "b_contents"):
        for _walk in range(2):  # each knowledge is walked once per component
            registry.add_db(get_postgres_db(contents_table=table))

    assert warnings == []
    assert registry.dbs == [
        get_postgres_db(),
        get_postgres_db(contents_table="a_contents"),
        get_postgres_db(contents_table="b_contents"),
    ]
    assert registry.get_db(DB_ID) is agent_db
