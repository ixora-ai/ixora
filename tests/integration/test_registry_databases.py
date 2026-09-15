"""Integration tier — the registry holds the knowledge bases' live vector dbs.

The unit tier stubs ``create_knowledge_entries`` because constructing a
``Knowledge`` opens Postgres (agno's ``Knowledge.__post_init__`` creates the
vector table). Here the real singletons are used, so this pins what #253
actually needs: ``create_registry()`` hands agno the very ``PgVector`` each
knowledge base searches through, and the AgentOS knowledge walk
(``registry.add_vector_db`` once per component) adds nothing and warns about
nothing.

As ``test_db_migrate.py`` notes, the singletons' ``PgVector`` binds ``db_url``
at import, so their vector tables live in the ``DB_*`` database rather than
``agentos_test``; ``test_engine`` still redirects the contents dbs.
"""

from __future__ import annotations

import pytest


@pytest.fixture
def registry(monkeypatch, test_engine):  # type: ignore[no-untyped-def]
    # SlackTools constructs eagerly; a dummy token keeps create_registry() happy
    # in CI without a real Slack workspace (no network at construction).
    monkeypatch.setenv("SLACK_TOKEN", "xoxb-test-dummy")
    from registry import create_registry

    return create_registry()


def test_registry_holds_the_knowledge_bases_own_vector_dbs(
    registry, monkeypatch: pytest.MonkeyPatch
) -> None:
    import agno.registry.registry as registry_mod

    from registry.databases import create_knowledge_entries

    knowledge = create_knowledge_entries()
    assert len(registry.vector_dbs) == len(knowledge) == 3
    for entry, kb in zip(registry.vector_dbs, knowledge, strict=True):
        assert entry is kb.vector_db
    assert len({entry.id for entry in registry.vector_dbs}) == 3

    warnings: list[str] = []
    monkeypatch.setattr(registry_mod, "log_warning", warnings.append)
    for kb in knowledge:
        for _walk in range(2):  # each knowledge is walked once per component
            registry.add_vector_db(kb.vector_db)

    assert warnings == []
    assert len(registry.vector_dbs) == 3
