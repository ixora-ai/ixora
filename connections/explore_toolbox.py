"""Explore a Toolbox connection (``postgres``, ``mysql``, ``sqlite``, …).

The ops ``schemas``, ``tables``, ``columns`` and ``sql`` run on the explore
process of the connection (:class:`toolbox.supervisor.ProcessKey` kind
``explore``), through the type's built-in tools, which
:func:`sources.service.explore_prebuilt` attaches:

=========== ============================ ======================= =========================
Op          postgres                     mysql                   sqlite
=========== ============================ ======================= =========================
``sql``     ``execute_sql``              ``execute_sql``         ``execute_sql``
``tables``  ``list_tables``              ``list_tables``         ``list_tables``
``schemas`` ``list_schemas``             ``SHOW DATABASES``      unsupported
``columns`` ``information_schema``       ``information_schema``  ``pragma_table_info``
=========== ============================ ======================= =========================

Any other type gets the tools its prebuilt file has
(:func:`sources.service.explore_tools`): ``sql`` on its read-only
``-execute-sql`` tool when it has one (Spanner's ``execute_sql_readonly``),
``tables`` on ``list_tables``, and ``schemas`` on ``list_schemas``, shaped as
on postgres when its kind is ``postgres-list-schemas`` and returned as it is
otherwise. An argument the tool does not declare in ``tools/list`` is not
sent, and a ``list_tables`` row of another shape comes back unchanged. A
``tables`` schema filter applies only to the rows that name a schema; it
keeps the others, and ``meta.note`` says it was not applied to them.

A schema or table name that goes into a fixed query must match
:data:`IDENTIFIER` (422 ``invalid_identifier``). ``sql`` runs whatever the
login may run: on a Toolbox type the login's grants are the boundary, and the
read-only session settings of a ``read_only`` connection are a default, not a
cap. ``tool`` runs one manifest tool on a process of its own (kind ``tool``),
which stops after the call. The IBM i ops ``describe``, ``related``,
``validate`` and ``services`` answer 400 ``explore_ibmi_only``.

The answer is the IBM i envelope (``meta.rows``, ``truncated``, ``ran_as``,
``connection`` and ``via: explore``), so a client renders every type one way.
"""

from __future__ import annotations

import json

import fnmatch
import re
import time
from typing import Any

from agents.tools.ibmi.envelope import (
    PREFLIGHT_READ_ONLY_VIOLATION,
    Envelope,
    Source,
)
from app.errors import ApiError
from auth.principals import Principal
from connections.service import Connection

IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]{0,62}$")
# How many schemas ``list_schemas`` returns (its own default is 10).
SCHEMA_LIMIT = 1000
TOOLBOX_ERROR = "RUNTIME_TOOLBOX_ERROR"
TOOLBOX_UNAVAILABLE = "RUNTIME_TOOLBOX_UNAVAILABLE"
TOOLBOX_AT_CAPACITY = "RUNTIME_TOOLBOX_AT_CAPACITY"


def _identifier(value: str, what: str) -> str:
    if not IDENTIFIER.match(value):
        raise ApiError(
            422,
            "invalid_identifier",
            f"{what} {value!r} is not a plain identifier "
            "(letters, digits, _ and $, at most 63, not starting with a digit)",
        )
    return value


def _unsupported(op: str, type_: str) -> ApiError:
    return ApiError(
        400,
        "explore_op_unsupported",
        f"explore {op} has no tool on a {type_} connection",
    )


def _like(
    rows: list[dict[str, Any]], column: str, pattern: str
) -> list[dict[str, Any]]:
    """The rows whose ``column`` matches ``pattern`` as SQL ``LIKE`` does
    (``%`` and ``_``), case-insensitive; a pattern with neither matches a
    substring."""
    if not pattern:
        return rows
    if "%" not in pattern and "_" not in pattern:
        glob = f"*{pattern}*"
    else:
        glob = "".join(
            "*" if c == "%" else "?" if c == "_" else re.sub(r"([\[\]*?])", r"[\1]", c)
            for c in pattern
        )
    return [
        r
        for r in rows
        if fnmatch.fnmatchcase(str(r.get(column, "")).lower(), glob.lower())
    ]


def plan(op: Any, connection: Connection) -> tuple[str, dict[str, Any], Any]:
    """``(built-in tool, its arguments, how to shape its rows)`` of ``op`` on
    the connection's explore process. Raises the request's refusals."""
    from connections.explore import (
        ColumnsOp,
        SchemasOp,
        SqlOp,
        TablesOp,
    )
    from sources.service import explore_tools

    type_ = connection.type
    roles = explore_tools(type_)

    def need(role: str) -> str:
        if role not in roles:
            raise _unsupported(op.op, type_)
        return roles[role]

    match op:
        case SqlOp():
            return need("sql"), {"sql": op.statement}, None
        case TablesOp():
            schema = op.schema_name

            def tables(rows: list[dict[str, Any]]) -> Any:
                out = [_table(r, type_) for r in rows]
                if not schema:
                    return out
                # Only a row that names its schema can be filtered on it.
                unnamed = sum(1 for r in out if r.get("schema_name") is None)
                kept = [
                    r
                    for r in out
                    if r.get("schema_name") is None or r["schema_name"] == schema
                ]
                if not unnamed:
                    return kept
                return kept, (
                    f"The schema filter {schema!r} was not applied to {unnamed} "
                    f"of {len(out)} rows, because list_tables on {type_} gave "
                    "them no schema_name."
                )

            # run() drops output_format where the tool does not declare it.
            return need("list_tables"), {"output_format": "simple"}, tables
        case SchemasOp():
            if "list_schemas" in roles:
                if _kind(type_, roles["list_schemas"]) == "postgres-list-schemas":
                    return (
                        roles["list_schemas"],
                        {"limit": SCHEMA_LIMIT},
                        lambda rows: _like(rows, "schema_name", op.filter),
                    )
                # Another kind (bigtable-list-schemas): its own rows.
                return roles["list_schemas"], {}, None
            if type_ == "mysql":
                return (
                    need("sql"),
                    {"sql": "SHOW DATABASES"},
                    lambda rows: _like(
                        [{"schema_name": r.get("Database")} for r in rows],
                        "schema_name",
                        op.filter,
                    ),
                )
            raise _unsupported(op.op, type_)
        case ColumnsOp():
            table = _identifier(op.table_name, "Table")
            if type_ == "sqlite":
                sql = (
                    'SELECT name, type, "notnull", dflt_value, pk '
                    f"FROM pragma_table_info('{table}')"
                )
                return need("sql"), {"sql": sql}, None
            if type_ in ("postgres", "mysql"):
                schema = _identifier(op.schema_name or "", "Schema")
                sql = (
                    # Aliased: MySQL names information_schema columns in capitals.
                    "SELECT column_name AS column_name, data_type AS data_type, "
                    "is_nullable AS is_nullable, column_default AS column_default "
                    "FROM information_schema.columns "
                    f"WHERE table_schema = '{schema}' AND table_name = '{table}' "
                    "ORDER BY ordinal_position"
                )
                return need("sql"), {"sql": sql}, None
            raise _unsupported(op.op, type_)
    raise ApiError(
        400,
        "explore_ibmi_only",
        f"explore {op.op} runs on an ibmi connection only",
    )


def _kind(type_: str, tool: str) -> str:
    """The Toolbox kind (``type``) of the prebuilt ``tool`` of ``type_``."""
    from toolbox.render import load_prebuilt

    found = load_prebuilt(type_)
    return "" if found is None else str(found.tools[tool].get("type", ""))


def _table(row: dict[str, Any], type_: str) -> dict[str, Any]:
    """A ``list_tables`` row as ``schema_name`` and ``object_name``: the
    simple form of Postgres, MySQL and others, and SQLite's, one
    ``object_details`` JSON text ``{"name": ...}`` in schema ``main``. A
    row of another shape (Oracle's ``TABLE_NAME`` and ``OWNER``) comes back
    as it is."""
    if "object_name" in row:
        return {k: v for k, v in row.items() if k != "object_details"}
    if "object_details" not in row:
        return row
    details = row.get("object_details")
    if isinstance(details, str):
        details = json.loads(details)
    name = details.get("name") if isinstance(details, dict) else None
    schema = "main" if type_ == "sqlite" else row.get("schema_name")
    return {"schema_name": schema, "object_name": name}


def declared(arguments: dict[str, Any], schema: Any) -> dict[str, Any]:
    """``arguments`` without those the tool's input ``schema`` (as Toolbox
    lists it) does not declare; all of them when the schema is unknown."""
    if not isinstance(schema, dict):
        return arguments
    properties = schema.get("properties") or {}
    return {k: v for k, v in arguments.items() if k in properties}


def tool_document(op: Any, connection: Connection) -> dict[str, Any]:
    """The one manifest tool ``op`` names, on the connection's source, as
    the temporary process runs it. Raises the request's refusals."""
    from sources.service import EXPLORE_SOURCE

    from app.manifest.schema import ManifestError
    from app.manifest.v3 import _check_tools

    if op.source_type != connection.type:
        raise ApiError(
            400,
            "source_type_mismatch",
            f"Tool '{op.tool}' runs on a {op.source_type} source; "
            f"connection {connection.name} is {connection.type}",
        )
    definition = dict(op.definition)
    try:
        _check_tools(
            {op.tool: {**definition, "source": EXPLORE_SOURCE}},
            {EXPLORE_SOURCE: {"type": connection.type}},
        )
    except ManifestError as exc:
        raise ApiError(400, "manifest_invalid", exc.detail) from exc
    return {**definition, "source": EXPLORE_SOURCE}


def _ran_as(connection: Connection) -> str:
    from sources.service import ran_as

    return ran_as(connection)


def _envelope(
    command: str,
    connection: Connection,
    started: float,
    *,
    rows: list[dict[str, Any]] | None = None,
    limit: int | None = None,
    code: str | None = None,
    message: str = "",
    note: str | None = None,
) -> Envelope:
    elapsed = round((time.monotonic() - started) * 1000, 2)
    ixora = {"tool": command, "elapsed_ms": elapsed, "source": Source.RUNTIME}
    meta: dict[str, Any] = {
        "ran_as": _ran_as(connection),
        "connection": connection.name,
        "via": "explore",
    }
    if code is not None:
        return Envelope(
            {
                "ok": False,
                "command": command,
                "error": {"code": code, "message": message},
                "meta": meta,
                "ixora": ixora,
            }
        )
    data = list(rows or [])
    if limit is not None and len(data) > limit:
        data = data[:limit]
        meta["truncated"] = True
    meta["rows"] = len(data)
    if note is not None:
        meta["note"] = note
    return Envelope(
        {"ok": True, "command": command, "data": data, "meta": meta, "ixora": ixora}
    )


def run(principal: Principal, connection: Connection, op: Any) -> Envelope:
    """Run ``op`` on the Toolbox connection as ``principal`` (module docs).
    Blocks: call it off the event loop."""
    import toolbox.service as toolbox
    from connections.explore import SqlOp, ToolOp
    from sources.service import get_sources_service

    started = time.monotonic()
    service = get_sources_service()
    key = service.explore_key(connection)
    supervisor = toolbox.get_supervisor()
    limit: int | None = op.limit if isinstance(op, SqlOp | ToolOp) else None
    render = None
    if isinstance(op, ToolOp):
        document = tool_document(op, connection)
        if document.get("confirm") is True:
            return _envelope(
                op.tool,
                connection,
                started,
                code=PREFLIGHT_READ_ONLY_VIOLATION,
                message=(
                    f"Tool '{op.tool}' changes data (confirm: true) and exploration "
                    "is read-only. Its test is a verify run of the agent, which "
                    "pauses the tool for your approval."
                ),
            )
        tool, arguments, shape = op.tool, dict(op.parameters), None
        key = toolbox.ProcessKey("tool", None, None, key.sources)

        def render() -> toolbox.Rendered:
            return service.load(key, principal, tools={op.tool: document})

    else:
        tool, arguments, shape = plan(op, connection)
    try:
        lease = supervisor.lease(
            key, actor=principal, render=render, private=isinstance(op, ToolOp)
        )
    except toolbox.ToolboxAtCapacity as exc:
        return _envelope(
            tool, connection, started, code=TOOLBOX_AT_CAPACITY, message=exc.detail
        )
    except toolbox.ToolboxError as exc:
        return _envelope(
            tool, connection, started, code=TOOLBOX_UNAVAILABLE, message=exc.detail
        )
    try:
        from runtime.audit import record_call

        record_call(
            "explore",
            connection.name,
            connection.id,
            _ran_as(connection),
            "explore",
            principal.name,
        )
        if not isinstance(op, ToolOp):
            schema = toolbox.input_schema(supervisor, lease, tool)
            arguments = declared(arguments, schema)
        rows = toolbox.call_on(supervisor, lease, tool, arguments)
    except toolbox.ToolError as exc:
        return _envelope(
            tool, connection, started, code=TOOLBOX_ERROR, message=exc.detail
        )
    except toolbox.ToolboxBusy as exc:
        return _envelope(
            tool, connection, started, code=TOOLBOX_AT_CAPACITY, message=exc.detail
        )
    except toolbox.ToolboxError as exc:
        return _envelope(
            tool, connection, started, code=TOOLBOX_UNAVAILABLE, message=exc.detail
        )
    finally:
        lease.release()
    note = None
    if shape is not None:
        # A shape returns the rows, or the rows and a note for meta.note.
        shaped = shape(rows)
        rows, note = shaped if isinstance(shaped, tuple) else (shaped, None)
    return _envelope(tool, connection, started, rows=rows, limit=limit, note=note)
