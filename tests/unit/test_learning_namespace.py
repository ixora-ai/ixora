"""Unit tests for the learning factory and its namespaces.

Tier 1 — no infrastructure. Verifies that:
  * ``get_learning()`` hands out one memoized machine named ``ixora`` on the
    instance base, ``shared`` (the registry-declared shared resource), while
    a custom config builds a fresh unnamed (inline) machine on the base;
  * a manifest agent's mode picks its machine: ``shared`` (or no marker) the
    shared one, ``own`` and ``isolated`` one machine per namespace, built
    once, which for ``own`` also reads the base;
  * an agent's namespace writes each ``_`` of its id as ``.``;
  * the two-namespace reads interleave own and base entries and drop a base
    entry the agent has its own of; a write stays in the own namespace;
  * a machine on the platform default model follows a change of it in place,
    store configs included, and a pinned one keeps its model.

The factory's db / model / knowledge lookups are stubbed.
"""

from __future__ import annotations

from functools import cache
from typing import Any

import pytest
from agno.learn import LearningMachine

from learning import factory
from learning.factory import (
    DEFAULT_CONFIG,
    LEARNING_MACHINE_NAME,
    LearningConfig,
    get_learning,
    learning_for,
)
from learning.namespaces import (
    SHARED_NAMESPACE,
    TwoNamespaceEntityDb,
    TwoNamespaceLearnedKnowledgeStore,
    agent_namespace,
    interleave,
)


@pytest.fixture(autouse=True)
def _stub_factory_infra(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep ``_build_learning`` infra-free: no engine, no model, no PgVector.

    The memos are swapped for fresh caches so the test never populates (or
    clears) the process-wide machines other tiers rely on.
    """
    import learning.knowledge as knowledge_mod

    monkeypatch.setattr(factory, "get_postgres_db", lambda: None)
    monkeypatch.setattr(factory, "_default_learning_model", lambda: None)
    # setitem, not setattr: setattr's save-the-old-value getattr would trip
    # the module's lazy __getattr__ and build the real PgVector.
    monkeypatch.setitem(knowledge_mod.__dict__, "learned_knowledge", None)
    monkeypatch.setattr(
        factory,
        "_shared_learning",
        cache(
            lambda: factory._build_learning(DEFAULT_CONFIG, name=LEARNING_MACHINE_NAME)
        ),
    )
    monkeypatch.setattr(
        factory,
        "_agent_learning",
        cache(factory._agent_learning.__wrapped__),
    )


def test_default_learning_is_one_named_machine_on_the_base() -> None:
    shared = get_learning()
    assert isinstance(shared, LearningMachine)
    assert shared.namespace == SHARED_NAMESPACE == "shared"
    assert shared.name == LEARNING_MACHINE_NAME == "ixora"
    # Memoized: every agent, team, and the registry hold the same instance —
    # a distinct same-named machine would make strict rehydration refuse
    # the name as ambiguous.
    assert get_learning() is shared
    assert get_learning(DEFAULT_CONFIG) is shared


def test_custom_config_builds_an_unnamed_machine_on_the_base() -> None:
    custom = get_learning(LearningConfig(enable_learned_knowledge=False))
    assert custom.name is None  # inlined in its agent's config, not referenced
    assert custom is not get_learning()
    assert custom.namespace == SHARED_NAMESPACE
    assert custom.learned_knowledge is False


def test_shared_machine_carries_the_resolved_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """agno binds the first component's model into a model-less machine, so
    the shared machine must declare one up front."""
    sentinel = object()
    monkeypatch.setattr(factory, "_default_learning_model", lambda: sentinel)

    assert get_learning().model is sentinel


@pytest.mark.parametrize(
    ("agent_id", "namespace"),
    [
        ("x_person", "agent:x.person"),
        ("orders", "agent:orders"),
        ("user", "agent:user"),
        ("shared", "agent:shared"),
    ],
)
def test_an_agents_namespace_writes_underscores_as_dots(
    agent_id: str, namespace: str
) -> None:
    """No agent namespace holds ``_``, which agno uses to join an entity
    row's id, and none is agno's ``user``/``global`` or the base."""
    assert agent_namespace(agent_id) == namespace
    assert "_" not in agent_namespace(agent_id)


def test_the_mode_picks_the_machine() -> None:
    shared = learning_for("shared", "orders")
    own = learning_for("own", "orders")
    isolated = learning_for("isolated", "orders")

    assert shared is get_learning()
    assert own.namespace == isolated.namespace == "agent:orders"
    assert own is not isolated
    # Each carries the registry's name, so the agent's config keeps naming it.
    assert own.name == isolated.name == LEARNING_MACHINE_NAME
    # Only ``own`` reads the base.
    assert isinstance(own.learned_knowledge, TwoNamespaceLearnedKnowledgeStore)
    assert isinstance(own.entity_memory.db, TwoNamespaceEntityDb)  # type: ignore[union-attr]
    assert not isinstance(isolated.learned_knowledge, TwoNamespaceLearnedKnowledgeStore)
    assert isolated.entity_memory.db is None  # type: ignore[union-attr]
    # Each store saves to the agent's own namespace.
    assert own.learned_knowledge.config.namespace == "agent:orders"  # type: ignore[union-attr]
    assert isolated.learned_knowledge.namespace == "agent:orders"  # type: ignore[union-attr]
    assert own.entity_memory.namespace == "agent:orders"  # type: ignore[union-attr]


def test_one_machine_per_namespace_and_mode() -> None:
    assert learning_for("own", "orders") is learning_for("own", "orders")
    assert learning_for("own", "orders") is not learning_for("own", "billing")


def test_an_unknown_mode_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown learning mode"):
        learning_for("team", "orders")


def test_the_two_namespace_store_keeps_the_masking_schema() -> None:
    """A per-agent machine masks secrets as the shared one does."""
    store = learning_for("own", "orders").learned_knowledge
    assert store.config.schema is factory.RedactedLearnedKnowledge  # type: ignore[union-attr]


# --------------------------------------------------------------------------
# the attach step of the loader
# --------------------------------------------------------------------------


def _loaded(mode: Any, *, learning: Any = True) -> Any:
    from types import SimpleNamespace

    from app._agent_load import _attach_learning

    agent = SimpleNamespace(id=None, learning=get_learning() if learning else None)
    dependencies = {} if mode is None else {"learning": mode}
    _attach_learning(agent, {"id": "orders", "dependencies": dependencies})
    return agent


def test_a_config_without_a_marker_runs_the_shared_machine() -> None:
    assert _loaded(None).learning is get_learning()
    assert _loaded("shared").learning is get_learning()


@pytest.mark.parametrize("mode", ["own", "isolated"])
def test_an_own_mode_runs_the_agents_machine(mode: str) -> None:
    assert _loaded(mode).learning is learning_for(mode, "orders")


def test_an_unknown_marker_turns_learning_off() -> None:
    """Never the shared machine: an agent the base must not see stays out."""
    assert _loaded("team").learning is None


def test_an_agent_without_learning_gets_none() -> None:
    assert _loaded("own", learning=False).learning is None


def test_the_attached_machine_is_the_one_a_run_uses() -> None:
    """agno builds the run's machine from ``agent.learning`` lazily, and a
    run's copy shares it by reference."""
    from agno.agent import Agent
    from agno.db.in_memory import InMemoryDb

    from app._agent_load import _attach_learning

    agent = Agent(id="orders", db=InMemoryDb(), learning=get_learning())
    _attach_learning(agent, {"id": "orders", "dependencies": {"learning": "own"}})
    own = learning_for("own", "orders")
    assert agent.learning_machine is own
    assert agent.deep_copy().learning_machine is own


# --------------------------------------------------------------------------
# the two-namespace reads
# --------------------------------------------------------------------------


def test_interleave_takes_turns_and_drops_what_the_agent_has() -> None:
    own = ["a1", "a2", "a3", "a4", "a5"]
    base = ["b1", "a2", "b2"]
    assert interleave(own, base, 5, str) == ["a1", "b1", "a2", "b2", "a3"]
    assert interleave([], base, None, str) == base
    assert interleave(own, [], 2, str) == ["a1", "a2"]


class _FakeDb:
    """agno's three entity reads, filtered by namespace, and its writes."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.upserts: list[dict[str, Any]] = []
        self.deleted: list[str] = []

    def _match(self, **kwargs: Any) -> list[dict[str, Any]]:
        return [
            r
            for r in self.rows
            if r["namespace"] == kwargs.get("namespace")
            and all(
                r.get(k) == kwargs[k]
                for k in ("entity_id", "entity_type")
                if kwargs.get(k) is not None
            )
        ]

    def get_learning(self, **kwargs: Any) -> dict[str, Any] | None:
        rows = self._match(**kwargs)
        return rows[0] if rows else None

    def get_learnings(self, **kwargs: Any) -> list[dict[str, Any]]:
        return self._match(**kwargs)[: kwargs.get("limit")]

    def search_learnings(self, **kwargs: Any) -> list[dict[str, Any]]:
        return self._match(**kwargs)

    def upsert_learning(self, **kwargs: Any) -> None:
        self.upserts.append(kwargs)

    def delete_learning(self, id: str) -> bool:  # noqa: A002
        self.deleted.append(id)
        return True

    def other(self) -> str:
        return "passed through"


def _row(namespace: str, entity_id: str) -> dict[str, Any]:
    return {
        "namespace": namespace,
        "entity_type": "system",
        "entity_id": entity_id,
        "learning_id": f"entity_{namespace}_system_{entity_id}",
    }


def test_entity_reads_of_the_own_namespace_also_read_the_base() -> None:
    own = "agent:orders"
    fake = _FakeDb(
        [
            _row(own, "ordhdr"),
            _row(SHARED_NAMESPACE, "ordhdr"),
            _row(SHARED_NAMESPACE, "systables"),
            _row("agent:billing", "invoices"),
        ]
    )
    db = TwoNamespaceEntityDb(fake, own)

    listed = db.get_learnings(learning_type="entity_memory", namespace=own)
    assert [(r["namespace"], r["entity_id"]) for r in listed] == [
        (own, "ordhdr"),
        (SHARED_NAMESPACE, "systables"),
    ]
    found = db.search_learnings(query="x", namespace=own)
    assert {r["entity_id"] for r in found} == {"ordhdr", "systables"}
    # A base-only entity is read from the base; the agent's own copy wins.
    assert db.get_learning(namespace=own, entity_id="systables")["namespace"] == (
        SHARED_NAMESPACE
    )
    assert db.get_learning(namespace=own, entity_id="ordhdr")["namespace"] == own
    # Another agent's namespace is never read.
    assert db.get_learning(namespace=own, entity_id="invoices") is None
    # A read of another namespace is passed through unchanged.
    assert db.get_learnings(namespace=SHARED_NAMESPACE) == fake.get_learnings(
        namespace=SHARED_NAMESPACE
    )
    assert db.other() == "passed through"


def test_entity_writes_stay_in_the_own_namespace() -> None:
    own = "agent:orders"
    fake = _FakeDb([])
    db = TwoNamespaceEntityDb(fake, own)

    db.upsert_learning(
        id=f"entity_{own}_system_systables",
        namespace=own,
        content={"namespace": SHARED_NAMESPACE, "facts": []},
    )
    assert fake.upserts[0]["content"]["namespace"] == own
    # agno deletes the row it read when an entity changes type: never a base
    # row.
    assert db.delete_learning(id="entity_shared_system_systables") is False
    assert db.delete_learning(id=f"entity_{own}_system_systables") is True
    assert fake.deleted == [f"entity_{own}_system_systables"]


def test_the_two_namespace_store_searches_its_own_then_the_base(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from agno.learn import LearnedKnowledgeConfig
    from agno.learn.stores import LearnedKnowledgeStore

    calls: list[str | None] = []
    hits = {
        "agent:orders": [SimpleNamespace(title="Orders"), SimpleNamespace(title="A2")],
        SHARED_NAMESPACE: [SimpleNamespace(title="orders"), SimpleNamespace(title="B")],
    }

    def search(self: Any, query: str, user_id: Any = None, namespace: Any = None, limit: int = 5) -> list[Any]:  # fmt: skip
        calls.append(namespace)
        return hits[namespace or self.config.namespace]

    monkeypatch.setattr(LearnedKnowledgeStore, "search", search)
    store = TwoNamespaceLearnedKnowledgeStore(
        config=LearnedKnowledgeConfig(namespace="agent:orders")
    )

    found = store.search("orders")
    # The base "orders" is dropped: the agent has its own of that title.
    assert [h.title for h in found] == ["Orders", "B", "A2"]
    assert calls == ["agent:orders", SHARED_NAMESPACE]
    calls.clear()
    # A search of another namespace reads only that one.
    assert [h.title for h in store.search("x", namespace=SHARED_NAMESPACE)] == [
        "orders",
        "B",
    ]
    assert calls == [SHARED_NAMESPACE]


# --------------------------------------------------------------------------
# the default model
# --------------------------------------------------------------------------


def test_a_machine_on_the_default_follows_it_in_place(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from agents.base import ON_DEFAULT

    monkeypatch.setattr(factory, "_on_default", [])
    on_default = SimpleNamespace(id="old")
    setattr(on_default, ON_DEFAULT, True)
    monkeypatch.setattr(factory, "_default_learning_model", cache(lambda: on_default))
    shared = get_learning()
    own = learning_for("own", "orders")
    pinned = get_learning(LearningConfig(learning_model=SimpleNamespace(id="pin")))
    new = SimpleNamespace(id="new")

    factory.follow_default_model(lambda: new)

    assert shared.model is new
    assert shared.user_memory.model is new
    assert shared.session_context.model is new
    assert shared.decision_log.model is new
    assert own.model is new
    # The two-namespace store holds its model on its config.
    assert own.learned_knowledge.config.model is new  # type: ignore[union-attr]
    assert pinned.model.id == "pin"


def test_learned_knowledge_is_masked_as_it_is_built() -> None:
    machine = factory._build_learning(DEFAULT_CONFIG, name=None)
    schema = machine.learned_knowledge.schema  # type: ignore[union-attr]

    learning = schema(
        title="Reset SVC",
        learning="CHGUSRPRF USRPRF(SVC) PASSWORD(Winter25) then use sk-ant-" + "x" * 24,
        context="SET ENCRYPTION PASSWORD = 'k3y!'",
    )

    assert "Winter25" not in learning.learning
    assert "sk-ant-" not in learning.learning
    assert "k3y!" not in learning.context


def test_the_save_instructions_ask_for_the_source_in_the_title() -> None:
    for store in ("entity_memory", "learned_knowledge"):
        assert "Name the database or source" in DEFAULT_CONFIG.extra_instructions[store]
