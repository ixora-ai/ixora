"""Read ahead for a listing of stored agents or teams.

``GET /agents`` and ``GET /teams`` rebuild their page with agno's
``get_agents_from_components`` and ``get_teams_from_components``, which read
every component on its own: about five queries for each agent, and for each
member of a team. :func:`install` wraps both, so the whole page (team members
and nested teams included) is read in a fixed number of queries first
(:mod:`db.listing`). What agno builds, and what it leaves out, is unchanged.
"""

from __future__ import annotations

import functools
import json
from collections.abc import Iterable, Mapping
from typing import Any

from sqlalchemy import Text, cast, select

from db.listing import Listing, serving
from db.session import get_postgres_db
from runtime.agents import current_configs
from runtime.models import get_model_wiring


def _member_ids(config: Mapping[str, Any]) -> set[str]:
    """The stored agents and teams a team's config names as members."""
    return {
        str(member_id)
        for member in config.get("members") or []
        if isinstance(member, Mapping)
        and (member_id := member.get("agent_id") or member.get("team_id"))
    }


def _components(db: Any, ids: set[str]) -> dict[str, dict[str, Any]]:
    table = db._get_table(table_type="components")
    if table is None:
        return {}
    query = select(table).where(
        table.c.component_id.in_(ids), table.c.deleted_at.is_(None)
    )
    with db.Session() as session:
        return {
            row["component_id"]: dict(row) for row in session.execute(query).mappings()
        }


def read_ahead(db: Any, component_ids: Iterable[str]) -> Listing:
    """The rows agno and the load hook read for these components and, level by
    level, for the members of the teams among them."""
    ids: set[str] = set()
    components: dict[str, dict[str, Any]] = {}
    configs: dict[str, dict[str, Any]] = {}
    level = set(component_ids)
    while level:
        ids |= level
        found = _components(db, level)
        rows = current_configs(db, list(level), lambda config: cast(config, Text))
        components |= found
        configs |= rows
        level = {
            member
            for component_id, row in rows.items()
            if found.get(component_id, {}).get("component_type") == "team"
            for member in _member_ids(json.loads(row["config"]))
        } - ids
    return Listing(
        ids=frozenset(ids),
        components=components,
        configs=configs,
        overrides=get_model_wiring().overrides_of(ids),
    )


def _reading_ahead(original: Any) -> Any:
    @functools.wraps(original)
    def build(db: Any, components: list[dict[str, Any]], *args: Any, **kw: Any) -> Any:
        if not components or db is not get_postgres_db():
            return original(db, components, *args, **kw)
        with serving(read_ahead(db, (row["component_id"] for row in components))):
            return original(db, components, *args, **kw)

    build._ixora_read_ahead = True  # type: ignore[attr-defined]
    return build


def install() -> None:
    """Wrap agno's two builders, which its routers and ``get_agents`` and
    ``get_teams`` look up when they call them."""
    import agno.agent.agent as agents
    import agno.team.team as teams

    for module, name in (
        (agents, "get_agents_from_components"),
        (teams, "get_teams_from_components"),
    ):
        original = getattr(module, name)
        if not getattr(original, "_ixora_read_ahead", False):
            setattr(module, name, _reading_ahead(original))
