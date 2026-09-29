"""Unit tests for the learning factory and its shared namespace.

Tier 1 — no infrastructure. Verifies that:
  * every machine the factory builds uses the one shared ``"ibmi"`` namespace;
  * ``get_learning()`` hands out one memoized machine named ``ixora`` (the
    registry-declared shared resource), while a custom config builds a
    fresh unnamed (inline) machine;
  * a machine on the platform default model follows a change of it in place,
    store configs included, and a pinned one keeps its model.

The factory's db / model / knowledge lookups are stubbed.
"""

from __future__ import annotations

from functools import cache

from agno.learn import LearningMachine

from learning import factory
from learning.factory import (
    DEFAULT_CONFIG,
    LEARNING_MACHINE_NAME,
    LEARNING_NAMESPACE,
    LearningConfig,
    get_learning,
)


def _stub_factory_infra(monkeypatch) -> None:  # noqa: ANN001
    """Keep ``_build_learning`` infra-free: no engine, no model, no PgVector.

    The memo is swapped for a fresh cache so the test never populates (or
    clears) the process-wide shared machine other tiers rely on.
    """
    import learning.knowledge as knowledge_mod

    monkeypatch.setattr(factory, "get_postgres_db", lambda: None)
    monkeypatch.setattr(factory, "_default_learning_model", lambda: None)
    # setitem, not setattr: setattr's save-the-old-value getattr would trip
    # the module's lazy __getattr__ and build the real PgVector.
    monkeypatch.setitem(knowledge_mod.__dict__, "ibmi_knowledge", None)
    monkeypatch.setattr(
        factory,
        "_shared_learning",
        cache(
            lambda: factory._build_learning(DEFAULT_CONFIG, name=LEARNING_MACHINE_NAME)
        ),
    )


def test_default_learning_is_one_named_machine(monkeypatch) -> None:
    _stub_factory_infra(monkeypatch)

    shared = get_learning()
    assert isinstance(shared, LearningMachine)
    assert shared.namespace == LEARNING_NAMESPACE == "ibmi"
    assert shared.name == LEARNING_MACHINE_NAME == "ixora"
    # Memoized: every agent, team, and the registry hold the same instance —
    # a distinct same-named machine would make strict rehydration refuse
    # the name as ambiguous.
    assert get_learning() is shared
    assert get_learning(DEFAULT_CONFIG) is shared


def test_custom_config_builds_an_unnamed_machine(monkeypatch) -> None:
    _stub_factory_infra(monkeypatch)

    custom = get_learning(LearningConfig(enable_learned_knowledge=False))
    assert custom.name is None  # inlined in its agent's config, not referenced
    assert custom is not get_learning()
    assert custom.learned_knowledge is False


def test_shared_machine_carries_the_resolved_model(monkeypatch) -> None:
    """agno binds the first component's model into a model-less machine, so
    the shared machine must declare one up front."""
    _stub_factory_infra(monkeypatch)
    sentinel = object()
    monkeypatch.setattr(factory, "_default_learning_model", lambda: sentinel)

    assert get_learning().model is sentinel


def test_a_machine_on_the_default_follows_it_in_place(monkeypatch) -> None:
    from types import SimpleNamespace

    from agents.base import ON_DEFAULT

    _stub_factory_infra(monkeypatch)
    monkeypatch.setattr(factory, "_on_default", [])
    on_default = SimpleNamespace(id="old")
    setattr(on_default, ON_DEFAULT, True)
    monkeypatch.setattr(factory, "_default_learning_model", cache(lambda: on_default))
    shared = get_learning()
    pinned = get_learning(LearningConfig(learning_model=SimpleNamespace(id="pin")))
    new = SimpleNamespace(id="new")

    factory.follow_default_model(lambda: new)

    assert shared.model is new
    assert shared.user_memory.model is new
    assert shared.session_context.model is new
    assert shared.decision_log.model is new
    assert pinned.model.id == "pin"


def test_learned_knowledge_is_masked_as_it_is_built(monkeypatch) -> None:  # noqa: ANN001
    _stub_factory_infra(monkeypatch)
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
