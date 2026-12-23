"""The published tools: their rows, what each one runs, and the built-in switch.

What a caller sees: a tool whose agent or team its scopes can run
(``agents:run``, or ``agents:<id>:run``), and that has a published version. A
draft and an archived component have no tool, whoever asks: ``/mcp`` runs
published versions only.

Who changes a tool: the owner of its agent or team, or an admin
(:func:`runtime.agents.require_owner`). The switch is the admins'.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, get_args

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as upsert
from sqlalchemy.engine import Connection, Engine, Row
from sqlalchemy.exc import IntegrityError

from app.errors import ApiError
from auth.audit import record
from auth.principals import Principal
from auth.scopes import holds
from db.engine import get_engine
from db.session import get_postgres_db
from db.tables import mcp_tools, principals, runtime_settings
from runtime.agents import NotAgentOwner, require_owner, served_components

logger = logging.getLogger(__name__)

ToolKind = Literal["agent", "team"]
# agno's rule for a tool name, at the length model APIs accept (agno allows 128).
NAME_PATTERN = r"^[A-Za-z_][A-Za-z0-9_-]{0,63}$"
# The ``ixora.runtime_settings`` key of the built-in switch.
BUILTIN_KEY = "mcp_builtin_tools"
# Built-in tools that stay when the switch is off, for runs of published agents
# and teams: a named tool can return before its run is over.
RUN_TOOLS = frozenset({"get_run", "continue_run", "cancel_run"})


@dataclass(frozen=True)
class PublishedTool:
    name: str
    kind: ToolKind
    component_id: str
    # The tool's own description; None = the component's.
    custom_description: str | None
    # What clients are shown.
    description: str
    added_by: str | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class _Component:
    name: str
    description: str | None
    # agno's ``components.user_id``; None for a code-defined one.
    owner: str | None


def run_scope(kind: ToolKind, component_id: str) -> str:
    """The scope a caller needs to run, and so to see, the tool."""
    return f"{kind}s:{component_id}:run"


def _components(
    wanted: Iterable[tuple[ToolKind, str]],
) -> dict[tuple[ToolKind, str], _Component]:
    """What ``/mcp`` runs for each ``(kind, id)``: the code-defined component
    the instance serves, else the stored one when it has a published version.
    One with neither is left out. One query, through agno's own table handle."""
    found: dict[tuple[ToolKind, str], _Component] = {}
    stored: set[str] = set()
    for kind, component_id in wanted:
        if served := served_components(f"{kind}s", component_id):
            obj = served[0].obj
            found[kind, component_id] = _Component(
                obj.name or component_id, obj.description, None
            )
        else:
            stored.add(component_id)
    if not stored:
        return found
    db = get_postgres_db()
    table = db._get_table(table_type="components")
    if table is None:
        return found
    query = select(table).where(
        table.c.component_id.in_(stored),
        table.c.component_type.in_(get_args(ToolKind)),
        table.c.deleted_at.is_(None),
        table.c.current_version.is_not(None),
    )
    with db.Session() as session:
        for row in session.execute(query).mappings():
            key = (row["component_type"], row["component_id"])
            found.setdefault(
                key,
                _Component(
                    row["name"] or row["component_id"],
                    row["description"],
                    row["user_id"],
                ),
            )
    return found


def _tool(row: Row[Any], component: _Component) -> PublishedTool:
    return PublishedTool(
        name=row.name,
        kind=row.kind,
        component_id=row.component_id,
        custom_description=row.description,
        # A component can lose its description after it is published.
        description=row.description
        or component.description
        or f"Run the {row.kind} {component.name}.",
        added_by=row.added_by_name,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


_ROWS = select(mcp_tools, principals.c.name.label("added_by_name")).select_from(
    mcp_tools.outerjoin(principals, principals.c.id == mcp_tools.c.added_by)
)


def _read_builtin(db: Connection) -> bool:
    value = db.execute(
        select(runtime_settings.c.value).where(runtime_settings.c.key == BUILTIN_KEY)
    ).scalar_one_or_none()
    return not (isinstance(value, Mapping) and value.get("enabled") is False)


def _taken(name: str) -> ApiError:
    return ApiError(
        409, "mcp_tool_name_taken", f"An MCP tool named '{name}' already exists."
    )


def _not_found(name: str) -> ApiError:
    return ApiError(404, "mcp_tool_not_found", f"No published tool '{name}'.")


class McpToolsService:
    """Read and change the published tools."""

    def __init__(self, engine: Engine | None = None) -> None:
        self._engine = engine

    def _db(self) -> Engine:
        return self._engine or get_engine()

    def builtin_enabled(self) -> bool:
        with self._db().connect() as db:
            return _read_builtin(db)

    def set_builtin(self, principal: Principal, enabled: bool) -> None:
        """Serve the built-in tools, or not. Applies to the next request."""
        statement = upsert(runtime_settings).values(
            key=BUILTIN_KEY,
            value={"enabled": enabled},
            updated_by=principal.id,
            updated_at=func.now(),
        )
        with self._db().begin() as db:
            db.execute(
                statement.on_conflict_do_update(
                    index_elements=[runtime_settings.c.key],
                    set_={
                        "value": statement.excluded.value,
                        "updated_by": statement.excluded.updated_by,
                        "updated_at": statement.excluded.updated_at,
                    },
                )
            )
            record(db, "mcp_builtin.set", detail={"enabled": enabled})

    def visible(
        self, scopes: Sequence[str], name: str | None = None
    ) -> list[PublishedTool]:
        """The tools a caller holding ``scopes`` may run, by name; only
        ``name`` when given."""
        query = _ROWS.order_by(mcp_tools.c.name)
        if name is not None:
            query = query.where(mcp_tools.c.name == name)
        with self._db().connect() as db:
            rows = [
                row
                for row in db.execute(query)
                if holds(scopes, run_scope(row.kind, row.component_id))
            ]
        components = _components((row.kind, row.component_id) for row in rows)
        return [
            _tool(row, component)
            for row in rows
            if (component := components.get((row.kind, row.component_id)))
        ]

    def is_published(self, kind: str, component_id: str) -> bool:
        with self._db().connect() as db:
            return (
                db.scalar(
                    select(mcp_tools.c.name).where(
                        mcp_tools.c.kind == kind,
                        mcp_tools.c.component_id == component_id,
                    )
                )
                is not None
            )

    def add(
        self,
        principal: Principal,
        scoped_user_id: str | None,
        *,
        kind: ToolKind,
        component_id: str,
        name: str | None,
        description: str | None,
        reserved: frozenset[str],
    ) -> PublishedTool:
        """Publish an agent or team. ``scoped_user_id`` is agno's
        ``get_scoped_user_id``; ``reserved`` the built-in tools' names."""
        component = _components([(kind, component_id)]).get((kind, component_id))
        if component is None:
            raise ApiError(
                404, f"{kind}_not_found", f"No published {kind} '{component_id}'."
            )
        _require_owner(component_id, component.owner, scoped_user_id)
        if not (description or component.description):
            raise ApiError(
                422,
                "description_required",
                f"The {kind} '{component_id}' has no description. Give the tool "
                "one: a client's model chooses the tool by it.",
            )
        tool = name or component_id
        if not re.fullmatch(NAME_PATTERN, tool):
            raise ApiError(
                422,
                "mcp_tool_name_invalid",
                f"'{tool}' cannot be a tool name: use at most 64 letters, digits, "
                "hyphens and underscores, starting with a letter or underscore.",
            )
        if tool in reserved:
            raise _taken(tool)
        try:
            with self._db().begin() as db:
                existing = db.scalar(
                    select(mcp_tools.c.name).where(
                        mcp_tools.c.kind == kind,
                        mcp_tools.c.component_id == component_id,
                    )
                )
                if existing is not None:
                    raise ApiError(
                        409,
                        "mcp_tool_exists",
                        f"The {kind} '{component_id}' is already published as "
                        f"'{existing}'.",
                        tool=existing,
                    )
                db.execute(
                    insert(mcp_tools).values(
                        name=tool,
                        kind=kind,
                        component_id=component_id,
                        description=description,
                        added_by=principal.id,
                    )
                )
                record(
                    db,
                    "mcp_tool.add",
                    target=tool,
                    detail={"kind": kind, "component_id": component_id},
                )
                row = db.execute(_ROWS.where(mcp_tools.c.name == tool)).one()
        except IntegrityError:
            raise _taken(tool) from None
        return _tool(row, component)

    def update(
        self,
        name: str,
        scoped_user_id: str | None,
        changes: Mapping[str, str | None],
        reserved: frozenset[str],
    ) -> PublishedTool:
        """Set the tool's ``name`` or ``description`` (None: the component's
        own again)."""
        new_name = changes.get("name") or name
        if new_name in reserved:
            raise _taken(new_name)
        try:
            with self._db().begin() as db:
                row, component = self._owned(db, name, scoped_user_id)
                if component is None:
                    raise _not_found(name)
                if (
                    "description" in changes
                    and not changes["description"]
                    and not component.description
                ):
                    raise ApiError(
                        422,
                        "description_required",
                        f"The {row.kind} '{row.component_id}' has no description "
                        "of its own, so the tool needs one.",
                    )
                db.execute(
                    update(mcp_tools)
                    .where(mcp_tools.c.name == name)
                    .values(**changes, updated_at=func.now())
                )
                record(db, "mcp_tool.update", target=name, detail=dict(changes))
                row = db.execute(_ROWS.where(mcp_tools.c.name == new_name)).one()
        except IntegrityError:
            raise _taken(new_name) from None
        return _tool(row, component)

    def remove(self, name: str, scoped_user_id: str | None) -> None:
        with self._db().begin() as db:
            row, _ = self._owned(db, name, scoped_user_id)
            db.execute(delete(mcp_tools).where(mcp_tools.c.name == name))
            record(
                db,
                "mcp_tool.remove",
                target=name,
                detail={"kind": row.kind, "component_id": row.component_id},
            )

    @staticmethod
    def _owned(
        db: Connection, name: str, scoped_user_id: str | None
    ) -> tuple[Row[Any], _Component | None]:
        """The tool's row, locked, and its component, when the caller may
        change it. The component is None when it has no published version: only
        an admin may still remove that tool."""
        row = db.execute(
            select(mcp_tools).where(mcp_tools.c.name == name).with_for_update()
        ).one_or_none()
        if row is None:
            raise _not_found(name)
        component = _components([(row.kind, row.component_id)]).get(
            (row.kind, row.component_id)
        )
        owner = component.owner if component else None
        _require_owner(row.component_id, owner, scoped_user_id)
        return row, component

    def forget(self, component_id: str) -> None:
        """Drop the tools of a deleted stored component, keeping one whose
        code-defined agent or team shares its id."""
        with self._db().begin() as db:
            for name, kind in db.execute(
                select(mcp_tools.c.name, mcp_tools.c.kind).where(
                    mcp_tools.c.component_id == component_id
                )
            ).all():
                if served_components(f"{kind}s", component_id):
                    continue
                db.execute(delete(mcp_tools).where(mcp_tools.c.name == name))
                record(
                    db,
                    "mcp_tool.remove",
                    target=name,
                    detail={
                        "kind": kind,
                        "component_id": component_id,
                        "reason": "component deleted",
                    },
                )


def _require_owner(
    component_id: str, owner: str | None, scoped_user_id: str | None
) -> None:
    try:
        require_owner(component_id, owner, scoped_user_id)
    except NotAgentOwner as exc:
        raise ApiError(403, "not_agent_owner", str(exc)) from None


def get_mcp_tools() -> McpToolsService:
    return McpToolsService()


def forget_component(component_id: str) -> None:
    """Drop a deleted component's tools; logged, not raised (the delete it
    follows has committed). A tool left behind is never listed: its component
    has no published version."""
    try:
        get_mcp_tools().forget(component_id)
    except Exception:
        logger.exception("Could not remove the MCP tool of %r", component_id)
