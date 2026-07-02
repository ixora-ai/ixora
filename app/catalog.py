"""Declarative component catalog — target design for the registry redesign.

This is the shape the registry migration is moving toward: a flat, declarative
table of :class:`Component` records, each holding a *direct reference* to the
component's factory function. It replaces the AST-based key extraction and the
string ``module`` / ``attr`` indirection in ``app/registry.py``.

Why factories (not constructed instances)? Building an agent connects to
Postgres (db + learning), so a module that constructs at import time can only be
imported with live infrastructure — which is exactly why ``app/registry.py``
parses source with ``ast`` to read ``AGENT_ID`` without importing. Referencing a
zero-arg factory instead makes importing the catalog cheap and infra-free:
construction happens only when a *selected* component's factory is called.

Today a single component (``ibmi-agent``) is migrated as a proof of concept; it
is wired to this design in ``tests/integration/test_catalog_prototype.py``. See
the PR description for the full migration plan.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

ComponentKind = Literal["agents", "teams", "workflows", "knowledge"]


@dataclass(frozen=True)
class ComponentRef:
    """A dependency edge to another catalog component."""

    kind: ComponentKind
    key: str


@dataclass(frozen=True)
class Component:
    """A deployable component: its identity, metadata, and factory.

    ``factory`` is a zero-arg callable returning the concrete object
    (Agent / Team / Workflow / knowledge base). It is referenced directly — no
    module-path strings, no ``getattr``, no source parsing — so a rename or
    deletion is a hard import error, and an IDE can navigate straight to it.
    ``name`` / ``description`` are the catalog metadata the CLI manifest reads
    without having to construct the component.
    """

    key: str
    kind: ComponentKind
    factory: Callable[[], Any]
    name: str = ""
    description: str = ""
    dependencies: tuple[ComponentRef, ...] = field(default_factory=tuple)
    gated_by: str | None = None


def index_by_key(catalog: tuple[Component, ...]) -> dict[str, Component]:
    """Map catalog entries by key, rejecting duplicate keys."""
    index: dict[str, Component] = {}
    for component in catalog:
        if component.key in index:
            raise ValueError(f"Duplicate component key in catalog: {component.key}")
        index[component.key] = component
    return index
