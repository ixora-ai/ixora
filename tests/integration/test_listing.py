"""A listing reads ahead (:mod:`runtime.listing`): what ``GET /agents`` and
``GET /teams`` build from the rows read once is what agno builds on its own,
in a number of queries that does not grow with the page."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from functools import partial
from typing import Any

import pytest
from agno.agent.agent import list_agent_components
from agno.db.base import ComponentType
from agno.team.team import list_team_components
from sqlalchemy import event, insert
from sqlalchemy.engine import Engine

import agno.agent.agent as agents_mod
import agno.team.team as teams_mod
import app._agent_load  # noqa: F401  — wraps agno's two list builders
from db import listing
from db.session import get_postgres_db
from db.tables import agent_wiring, file_stores

MANAGED = {"ixora": {"managed_by": "manifest", "manifest": "ixora/v3"}}


def _agent(agent_id: str, store: str = "notes", **extra: Any) -> dict[str, Any]:
    shared = {"scope": "shared", "name": store, "access": "read_write"}
    return {
        "id": agent_id,
        "name": agent_id,
        "metadata": MANAGED,
        "ixora_definition": {"id": agent_id},
        "dependencies": {"filesystem": {"company": "none", "store": shared}},
        **extra,
    }


@pytest.fixture
def store(bound_engine: Engine) -> Iterator[Callable[..., None]]:
    """``store(id, config, owner=, publish=)`` saves an agent or team version."""
    db = get_postgres_db()
    ids: list[str] = []

    def save(
        component_id: str,
        config: dict[str, Any],
        owner: str | None = None,
        publish: bool = True,
    ) -> None:
        kind = ComponentType.TEAM if "members" in config else ComponentType.AGENT
        if component_id not in ids:
            ids.append(component_id)
            db.upsert_component(
                component_id, kind, name=component_id, user_id=owner, metadata=MANAGED
            )
        db.upsert_config(
            component_id,
            config,
            stage="published" if publish else "draft",
        )

    yield save
    for component_id in reversed(ids):
        db.delete_component(component_id, hard_delete=True, require_no_dependents=False)


def _statements(engine: Engine, build: Callable[[], Any]) -> int:
    """How many statements ``build`` sends."""
    seen: list[str] = []

    def count(conn: Any, cursor: Any, statement: str, *_: Any) -> None:
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", count)
    try:
        build()
    finally:
        event.remove(engine, "before_cursor_execute", count)
    return len(seen)


def _built(component: Any) -> dict[str, Any]:
    """What tells two builds of one component apart."""
    return {
        "id": component.id,
        "version": component._version,
        "stage": component._stage,
        "model": getattr(component.model, "id", None),
        "dependencies": component.dependencies,
        "tools": [t.name for t in component.tools or []],
        "members": [_built(m) for m in getattr(component, "members", None) or []],
    }


def _both(module: Any, name: str, rows: list[dict[str, Any]], **kw: Any) -> list[Any]:
    """The components built with the rows read ahead, checked against agno's
    own builder, which reads each one."""
    builder, db = getattr(module, name), get_postgres_db()
    ahead = [_built(c) for c in builder(db=db, components=rows, **kw)]
    alone = [_built(c) for c in builder.__wrapped__(db=db, components=rows, **kw)]
    assert ahead == alone
    assert listing.current() is None
    return ahead


def test_agents_build_as_agno_builds_them(
    bound_engine: Engine, store: Callable[..., None]
) -> None:
    """The current version, a draft with none, an override, and a private
    store another owner's agent does not get."""
    with bound_engine.begin() as conn:
        conn.execute(insert(file_stores).values(name="hers", owner="eve", private=True))
        conn.execute(
            insert(agent_wiring).values(agent_id="li-override", model="openai:gpt-x")
        )
    store("li-old", _agent("li-old", description="first"))
    store("li-old", _agent("li-old", description="second"))
    store("li-draft", _agent("li-draft"), owner="adam", publish=False)
    store("li-override", _agent("li-override"))
    store("li-refused", _agent("li-refused", store="hers"), owner="adam")
    store("li-hers", _agent("li-hers", store="hers"), owner="eve")
    store("li-gone", _agent("li-gone"))
    rows = [
        r
        for r in list_agent_components(get_postgres_db())
        if r["component_id"].startswith("li-")
    ]
    # Archived after the page was read: neither way builds it.
    get_postgres_db().delete_component("li-gone")

    built = {c["id"]: c for c in _both(agents_mod, "get_agents_from_components", rows)}

    assert set(built) == {"li-old", "li-draft", "li-override", "li-refused", "li-hers"}
    assert built["li-old"]["version"] == 2
    assert built["li-override"]["model"] == "gpt-x"
    assert "filesystem" in built["li-hers"]["tools"]
    assert "filesystem" not in built["li-refused"]["tools"]


def test_teams_build_with_their_published_members(
    bound_engine: Engine, store: Callable[..., None]
) -> None:
    """A list holds a team's published members, nested teams included, for
    every caller: agno leaves a draft out, its owner's list too."""
    store("li-a", _agent("li-a"), owner="eve")
    store("li-draft", _agent("li-draft"), owner="eve", publish=False)
    team = {"metadata": MANAGED, "mode": "coordinate"}
    a, draft = ({"type": "agent", "agent_id": i} for i in ("li-a", "li-draft"))
    store("li-inner", {**team, "name": "inner", "members": [a]})
    nested = {"type": "team", "team_id": "li-inner"}
    store("li-outer", {**team, "name": "outer", "members": [a, draft, nested]})
    store(
        "li-hers",
        {**team, "name": "hers", "members": [a]},
        owner="eve",
        publish=False,
    )

    for caller, listed in (
        (None, {"li-inner", "li-outer", "li-hers"}),
        ("adam", {"li-inner", "li-outer"}),
        ("eve", {"li-inner", "li-outer", "li-hers"}),
    ):
        rows = [
            r
            for r in list_team_components(get_postgres_db(), user_id=caller)
            if r["component_id"].startswith("li-")
        ]
        built = {
            c["id"]: c
            for c in _both(teams_mod, "get_teams_from_components", rows, user_id=caller)
        }
        assert set(built) == listed
        members = built["li-outer"]["members"]
        assert [m["id"] for m in members] == ["li-a", "li-inner"]
        assert [m["id"] for m in members[-1]["members"]] == ["li-a"]


def test_a_page_is_the_callers_own(
    bound_engine: Engine, store: Callable[..., None]
) -> None:
    store("li-shared", _agent("li-shared"), owner="eve")
    store("li-hers", _agent("li-hers"), owner="eve", publish=False)
    store("li-his", _agent("li-his"), owner="adam", publish=False)
    for caller, expected in (
        ("adam", {"li-shared", "li-his"}),
        ("eve", {"li-shared", "li-hers"}),
        (None, {"li-shared", "li-hers", "li-his"}),
    ):
        rows = [
            r
            for r in list_agent_components(get_postgres_db(), user_id=caller)
            if r["component_id"].startswith("li-")
        ]
        built = _both(agents_mod, "get_agents_from_components", rows)
        assert {c["id"] for c in built} == expected


def test_a_longer_page_takes_no_more_queries(
    bound_engine: Engine, store: Callable[..., None]
) -> None:
    for i in range(12):
        store(f"li-{i}", _agent(f"li-{i}"))
    db = get_postgres_db()
    rows = [r for r in list_agent_components(db) if r["component_id"].startswith("li-")]
    build = agents_mod.get_agents_from_components
    build(db=db, components=rows)  # Reads the default model, kept for a while.
    counts = [
        _statements(bound_engine, partial(build, db=db, components=page))
        for page in (rows[:2], rows)
    ]

    assert len(rows) == 12
    assert counts[0] == counts[1] <= 6
