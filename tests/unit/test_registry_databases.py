"""Unit coverage for ``registry.databases.create_vector_db_entries``.

agno's ``Registry.add_vector_db`` dedupes vector dbs by ``id`` and warns about
every *distinct* instance that shares one. ``PgVector`` derives its id from
``(db_url, table_name)``, so a registry entry rebuilt from the same URL and
table as a knowledge base's own ``vector_db`` is equal-but-distinct, and every
time AgentOS walks a component's knowledge
(``_collect_components_from_knowledge -> registry.add_vector_db``) it logs
``Registry: multiple distinct vector dbs share '<id>'`` (#253). The registry
must hold the knowledge bases' own instances.

The real knowledge singletons open Postgres on construction (agno's
``Knowledge.__post_init__`` creates the vector table), so
``create_knowledge_entries`` is stubbed here with bare ``PgVector`` instances,
which only build a lazy engine and table metadata. The live singletons are
covered in ``tests/integration/test_registry_databases.py``.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from agno.registry import Registry
from agno.vectordb.pgvector import PgVector

import registry.databases as databases_mod
from registry.databases import create_vector_db_entries

_DB_URL = "postgresql+psycopg://ai:ai@localhost:5432/ai"
_TABLES = ("ibmi_learned_knowledge", "security_knowledge", "user_knowledge")


@pytest.fixture
def knowledge(monkeypatch: pytest.MonkeyPatch) -> list[SimpleNamespace]:
    """Stand-ins for the knowledge singletons, each holding its own ``PgVector``."""
    kbs = [
        SimpleNamespace(vector_db=PgVector(db_url=_DB_URL, table_name=table))
        for table in _TABLES
    ]
    monkeypatch.setattr(databases_mod, "create_knowledge_entries", lambda: kbs)
    monkeypatch.setattr("knowledge.bases.custom_knowledge", lambda: [])
    return kbs


def test_vector_db_entries_are_the_knowledge_bases_own_instances(
    knowledge: list[SimpleNamespace],
) -> None:
    entries = create_vector_db_entries()

    assert len(entries) == 3
    for entry, kb in zip(entries, knowledge, strict=True):
        assert entry is kb.vector_db


def test_registry_receives_one_vector_db_per_table_and_never_warns(
    knowledge: list[SimpleNamespace], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Replay the boot-time ``add_vector_db`` sequence against a real ``Registry``."""
    import agno.registry.registry as registry_mod

    warnings: list[str] = []
    monkeypatch.setattr(registry_mod, "log_warning", warnings.append)

    registry = Registry(vector_dbs=create_vector_db_entries())
    for kb in knowledge:
        for _walk in range(2):  # each knowledge is walked once per component
            registry.add_vector_db(kb.vector_db)

    assert warnings == []
    assert registry.vector_dbs == [kb.vector_db for kb in knowledge]

    # The shape this replaces: a copy rebuilt from the same URL and table is a
    # distinct object under the same id, and every walk reports it.
    registry.add_vector_db(PgVector(db_url=_DB_URL, table_name=_TABLES[0]))
    assert warnings == [
        f"Registry: multiple distinct vector dbs share '{knowledge[0].vector_db.id}'; "
        "keeping the first. Give them distinct ids/names to avoid one shadowing "
        "the other."
    ]
    assert len(registry.vector_dbs) == 3
