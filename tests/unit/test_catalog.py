"""Tier 1: the catalog machinery (no infra — uses dummy factories).

Construction of real components needs Postgres and is exercised in
``tests/integration/test_catalog_prototype.py``.
"""

from __future__ import annotations

import pytest

from app.catalog import Component, ComponentRef, index_by_key


def _dummy_factory() -> object:
    return object()


def test_component_holds_a_direct_factory_reference() -> None:
    component = Component(key="x", kind="agents", factory=_dummy_factory, name="X")
    assert component.factory is _dummy_factory
    assert component.factory() is not None
    assert component.kind == "agents"
    assert component.dependencies == ()
    assert component.gated_by is None


def test_index_by_key_maps_entries() -> None:
    a = Component("a", "agents", _dummy_factory)
    b = Component("b", "teams", _dummy_factory)
    assert index_by_key((a, b)) == {"a": a, "b": b}


def test_index_by_key_rejects_duplicates() -> None:
    a = Component("dup", "agents", _dummy_factory)
    b = Component("dup", "teams", _dummy_factory)
    with pytest.raises(ValueError, match="Duplicate component key"):
        index_by_key((a, b))


def test_dependencies_are_typed_refs() -> None:
    component = Component(
        "team",
        "teams",
        _dummy_factory,
        dependencies=(ComponentRef("agents", "a"), ComponentRef("knowledge", "kb")),
    )
    assert component.dependencies[0] == ComponentRef("agents", "a")
    assert component.dependencies[1].key == "kb"
