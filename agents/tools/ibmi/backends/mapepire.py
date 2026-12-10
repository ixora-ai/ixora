"""Mapepire execution backend — runs IBM i tool calls in-process.

The executor lives in the API: this backend speaks the Mapepire WebSocket
protocol directly from the AgentOS process (:mod:`mapepire`), running the
same SQL ``ibmi-mcp-server`` used to run for each tool. The toolkit's
preflight/scope/HITL prologue runs first and the Envelope on the way out
keeps the shape agents have always seen.

What this module owns:

1. **Call → SQL** — the builtin server tools (``execute_sql``, ``validate_query``,
   ``list_schemas``, ``list_tables_in_schema``, ``get_table_columns``,
   ``get_related_objects``, ``describe_sql_object``) re-expressed as the
   catalog SQL the server runs;
   YAML tools (``run_tool`` / ``run_write_tool``) validated against their
   ``parameters`` spec (:func:`validate_tool_parameters`) and bound from their
   ``statement`` with ``:name`` markers converted to positional ``?`` binds.
2. **Target** — the stored connection of the source the tool runs on
   (:func:`runtime.resolve.resolve_target`). Its pinned server, JDBC
   options, and ``access`` mode, which sets the lexical read-only gate.
3. **QueryResult → Envelope** — success/failure normalized to the shared
   shape, stamped with the connection that ran it (``meta.ran_as``,
   ``meta.connection``) and how it was chosen (``meta.via``).

SECURITY: no value is ever interpolated into SQL here — every caller-supplied
value travels as a bind parameter. The only string assembly is of fixed SQL
fragments (the ``list_schemas`` WHERE clause, ``PARSE_STATEMENT``'s naming).

:class:`ExploreBackend` runs the same calls on one stored connection outside
any agent run (``POST /connections/{ref}/explore``), read-only whatever the
connection's access.
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import regex
import yaml

from agents.config import PROJECT_TOOLS_DIR
from auth.principals import Principal
from config import settings
from connections.service import ConnectionsError, ConnectionTarget
from mapepire.connection import MAX_RESULT_BYTES, RESULT_OWNER
from mapepire import (
    LOOKUP_BUSY,
    MapepireAuthError,
    MapepireCertificateError,
    MapepireConnectionError,
    MapepireLookupBusy,
    MapepireQueryError,
    MapepireResultTooLarge,
    MapepireTimeoutError,
    QueryResult,
    get_pool,
)
from runtime.agents import ConnectionRequired
from runtime.audit import caller_name, record_call
from runtime.override import OVERRIDE_MARKER, OverrideConnectionGone
from runtime.resolve import (
    AgentNeedsConversion,
    ConnectionOwnerDisabled,
    ShadowedAgent,
    SourceConnectionGone,
    SubmitterInactive,
    Via,
    acting_principal,
    resolve_target,
    submitter,
    unattended,
)
from vault.errors import VaultError

from ..envelope import (
    PREFLIGHT_INVALID_INPUT,
    PREFLIGHT_READ_ONLY_VIOLATION,
    PREFLIGHT_TOOL_NOT_IN_SCOPE,
    RUNTIME_CONNECTION_UNAVAILABLE,
    RUNTIME_MAPEPIRE_AUTH_FAILED,
    RUNTIME_MAPEPIRE_TIMEOUT,
    RUNTIME_MAPEPIRE_UNREACHABLE,
    RUNTIME_RESULT_TOO_LARGE,
    RUNTIME_TOOL_NOT_FOUND,
    Envelope,
    PreflightError,
    Source,
    _error_envelope,
    elapsed_ms_since,
)
from ..preflight import require_explore_sql, require_read_only_sql
from ..scope import component_dependencies
from .base import IBMiBackend

logger = logging.getLogger(__name__)

# Row ceilings. Each call fetches one row past its cap and reports truncation
# only when that row exists. Catalog listings keep the server tools' page size
# (their SQL fetches CATALOG_LIMIT + 1). Ad-hoc SQL and YAML tools are capped by
# IBMI_MAX_ROWS so a runaway SELECT cannot flood the model context; DDL
# generation returns one row per source line, so it gets its own, wider cap.
CATALOG_LIMIT = 100
DESCRIBE_MAX_ROWS = 20_000
PAGE_SIZE = 1000
# The ``pattern`` checks of one tool call stop matching after this many seconds,
# in all (a caller may declare any number of parameters).
PATTERN_TIMEOUT_SECONDS = 0.1

# ---------------------------------------------------------------------------
# Builtin server tools → SQL (same catalog queries ibmi-mcp-server runs)
# ---------------------------------------------------------------------------

_LIST_SCHEMAS_SELECT = (
    "SELECT SCHEMA_NAME, SCHEMA_TEXT, SYSTEM_SCHEMA_NAME, SCHEMA_SIZE "
    "FROM QSYS2.SYSSCHEMAS"
)
_LIST_SCHEMAS_TAIL = " ORDER BY SCHEMA_NAME OFFSET ? ROWS FETCH FIRST ? ROWS ONLY"
_HIDE_SYSTEM_SCHEMAS = "SCHEMA_NAME NOT LIKE 'Q%' AND SCHEMA_NAME NOT LIKE 'SYS%'"

_LIST_TABLES = (
    "SELECT T.TABLE_SCHEMA, T.TABLE_NAME, T.TABLE_TYPE, T.TABLE_TEXT, "
    "COALESCE(S.NUMBER_ROWS, 0) AS NUMBER_ROWS, T.COLUMN_COUNT "
    "FROM QSYS2.SYSTABLES T "
    "LEFT JOIN QSYS2.SYSTABLESTAT S "
    "ON T.TABLE_SCHEMA = S.TABLE_SCHEMA AND T.TABLE_NAME = S.TABLE_NAME "
    "WHERE T.TABLE_SCHEMA = UPPER(?) AND T.TABLE_TYPE IN ('T', 'V', 'P') "
    "AND (? = '*ALL' OR T.TABLE_NAME LIKE UPPER(?)) "
    "ORDER BY T.TABLE_TYPE, T.TABLE_NAME OFFSET ? ROWS FETCH FIRST ? ROWS ONLY"
)

_TABLE_COLUMNS = (
    "SELECT COLUMN_NAME, SYSTEM_COLUMN_NAME, DATA_TYPE, LENGTH, NUMERIC_SCALE, "
    "NUMERIC_PRECISION, IS_NULLABLE, HAS_DEFAULT, COLUMN_DEFAULT, COLUMN_TEXT, "
    "COLUMN_HEADING, ORDINAL_POSITION, CCSID, HIDDEN, IS_IDENTITY "
    "FROM QSYS2.SYSCOLUMNS2 WHERE TABLE_SCHEMA = UPPER(?) AND TABLE_NAME = UPPER(?) "
    "ORDER BY ORDINAL_POSITION"
)

_GENERATE_SQL = (
    "CALL QSYS2.GENERATE_SQL("
    "DATABASE_OBJECT_NAME => ?, DATABASE_OBJECT_LIBRARY_NAME => ?, "
    "DATABASE_OBJECT_TYPE => ?, CREATE_OR_REPLACE_OPTION => '1', "
    "PRIVILEGES_OPTION => '0', STATEMENT_FORMATTING_OPTION => '0', "
    "SOURCE_STREAM_FILE_END_OF_LINE => 'LF', SOURCE_STREAM_FILE_CCSID => 1208)"
)

_RELATED_OBJECTS = (
    "SELECT * FROM TABLE(SYSTOOLS.RELATED_OBJECTS(LIBRARY_NAME => ?, FILE_NAME => ?))"
)

# ``{naming}`` is ``*SYS`` or ``*SQL`` (:func:`build_builtin_call`), never caller text.
_PARSE_STATEMENT = (
    "SELECT * FROM TABLE(QSYS2.PARSE_STATEMENT("
    "SQL_STATEMENT => ?, NAMING => '{naming}', DECIMAL_POINT => '*PERIOD', "
    "SQL_STRING_DELIMITER => '*APOSTSQL')) AS P"
)


def _strip_terminator(sql: str) -> str:
    """Db2 for i rejects a trailing ``;`` on a single statement."""
    return sql.strip().rstrip(";").rstrip()


def build_builtin_call(
    server_tool: str, params: dict[str, Any]
) -> tuple[str, list[Any]] | None:
    """``(sql, binds)`` for a builtin server tool, or ``None`` if unmapped."""
    if server_tool == "execute_sql":
        return _strip_terminator(str(params["sql"])), []
    if server_tool == "validate_query":
        # Parse as the connection names objects: ``LIB/FILE`` under naming=system.
        naming = "*SYS" if params.get("naming", "").lower() == "system" else "*SQL"
        return _PARSE_STATEMENT.format(naming=naming), [
            _strip_terminator(str(params["sql_statement"]))
        ]
    if server_tool == "list_schemas":
        conditions: list[str] = []
        binds: list[Any] = []
        if not params.get("include_system", False):
            conditions.append(_HIDE_SYSTEM_SCHEMAS)
        if params.get("filter"):
            conditions.append("SCHEMA_NAME LIKE UPPER(?)")
            binds.append(params["filter"])
        where = (" WHERE " + " AND ".join(conditions)) if conditions else ""
        return _LIST_SCHEMAS_SELECT + where + _LIST_SCHEMAS_TAIL, [
            *binds,
            0,
            CATALOG_LIMIT + 1,
        ]
    if server_tool == "list_tables_in_schema":
        table_filter = params.get("table_filter") or "*ALL"
        return _LIST_TABLES, [
            params["schema_name"],
            table_filter,
            table_filter,
            0,
            CATALOG_LIMIT + 1,
        ]
    if server_tool == "get_table_columns":
        return _TABLE_COLUMNS, [params["schema_name"], params["table_name"]]
    if server_tool == "describe_sql_object":
        return _GENERATE_SQL, [
            params["object_name"],
            params.get("object_library") or "QSYS2",
            params.get("object_type") or "TABLE",
        ]
    if server_tool == "get_related_objects":
        sql = _RELATED_OBJECTS
        binds = [params["library_name"], params["file_name"]]
        if params.get("object_type_filter"):
            sql += " WHERE SQL_OBJECT_TYPE = ?"
            binds.append(params["object_type_filter"])
        return sql + " ORDER BY SQL_OBJECT_TYPE, SQL_NAME", binds
    return None


# ---------------------------------------------------------------------------
# YAML tools → SQL (``:name`` → ``?`` with YAML-declared defaults / types)
# ---------------------------------------------------------------------------


_TRUE_WORDS = frozenset({"true", "1", "yes", "on", "y"})
_FALSE_WORDS = frozenset({"false", "0", "no", "off", "n", ""})


def _coerce_scalar(value: Any, type_name: str | None, name: str) -> Any:
    """Coerce one value to its YAML type, mirroring the server's rules.

    Booleans become ``1`` / ``0`` because that is what the JT400 driver
    expects as a bind for a Db2 boolean-ish predicate.
    """
    try:
        if type_name == "integer":
            if isinstance(value, bool):
                return int(value)
            if isinstance(value, float):
                return int(value)
            return int(str(value).strip())
        if type_name == "float":
            return float(value)
        if type_name == "boolean":
            if isinstance(value, str):
                word = value.strip().lower()
                if word in _TRUE_WORDS:
                    return 1
                if word in _FALSE_WORDS:
                    return 0
                raise ValueError(word)
            return 1 if value else 0
        if type_name == "string":
            return str(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"parameter '{name}' is not a valid {type_name}: {value!r}"
        ) from exc
    return value


def _check_scalar(
    value: Any, definition: dict[str, Any], name: str, deadline: float
) -> None:
    """Enforce ``enum`` / ``min`` / ``max`` / ``minLength`` / ``maxLength`` /
    ``pattern``; the pattern stops matching at ``deadline`` (``time.monotonic``)."""
    enum = definition.get("enum")
    if enum is not None and value not in enum:
        raise ValueError(
            f"parameter '{name}' must be one of {list(enum)}; got {value!r}"
        )
    if isinstance(value, int | float) and not isinstance(value, bool):
        lo, hi = definition.get("min"), definition.get("max")
        if lo is not None and value < lo:
            raise ValueError(f"parameter '{name}' must be >= {lo}; got {value!r}")
        if hi is not None and value > hi:
            raise ValueError(f"parameter '{name}' must be <= {hi}; got {value!r}")
    if isinstance(value, str):
        lo, hi = definition.get("minLength"), definition.get("maxLength")
        if lo is not None and len(value) < lo:
            raise ValueError(
                f"parameter '{name}' must be at least {lo} characters; got {value!r}"
            )
        if hi is not None and len(value) > hi:
            raise ValueError(
                f"parameter '{name}' must be at most {hi} characters; got {len(value)}"
            )
        pattern = definition.get("pattern")
        if pattern is not None:
            # A caller-written pattern runs on the only worker's event loop:
            # bounded, since ``re`` has no timeout and holds the GIL. The time
            # left is never negative: ``regex`` reads that as no limit.
            try:
                ok = (
                    regex.search(
                        pattern, value, timeout=max(deadline - time.monotonic(), 0.0)
                    )
                    is not None
                )
            except regex.error as exc:
                raise ValueError(
                    f"parameter '{name}' has an invalid pattern in its YAML: {exc}"
                ) from exc
            except TimeoutError:
                raise ValueError(
                    f"parameter '{name}': its pattern {pattern!r} took too long to "
                    f"match (a tool's patterns get {PATTERN_TIMEOUT_SECONDS} s in "
                    "all); simplify the patterns in the tool's YAML"
                ) from None
            if not ok:
                raise ValueError(
                    f"parameter '{name}' must match pattern {pattern!r}; got {value!r}"
                )


def _coerce_array(
    value: Any, definition: dict[str, Any], name: str, deadline: float
) -> list[Any]:
    if not isinstance(value, list):
        raise ValueError(
            f"parameter '{name}' must be a JSON array; got {type(value).__name__}"
        )
    if not value:
        raise ValueError(f"parameter '{name}' must not be an empty array")
    lo, hi = definition.get("minLength"), definition.get("maxLength")
    if lo is not None and len(value) < lo:
        raise ValueError(
            f"parameter '{name}' needs at least {lo} items; got {len(value)}"
        )
    if hi is not None and len(value) > hi:
        raise ValueError(
            f"parameter '{name}' allows at most {hi} items; got {len(value)}"
        )
    item_type = definition.get("itemType", "string")
    item_def = {"enum": definition.get("enum")}
    items: list[Any] = []
    for item in value:
        coerced = _coerce_scalar(item, item_type, name)
        _check_scalar(coerced, item_def, name, deadline)
        items.append(coerced)
    return items


def validate_tool_parameters(
    values: dict[str, Any], definitions: list[dict[str, Any]]
) -> dict[str, Any]:
    """Apply a YAML tool's parameter spec to the supplied values.

    Mirrors the MCP server's parameter processor: unknown keys are rejected
    (listing the declared names), ``default`` fills a missing value, a
    missing *required* value is an error, a missing optional value with no
    default binds ``""``, scalars are coerced to their declared type
    (booleans to ``1``/``0``) and checked against ``enum`` / ``min`` /
    ``max`` / ``minLength`` / ``maxLength`` / ``pattern`` (all patterns within
    :data:`PATTERN_TIMEOUT_SECONDS`), and arrays are validated item by item
    (``itemType``, count bounds, non-empty). Raises :class:`ValueError` with a
    message the model can act on.
    """
    deadline = time.monotonic() + PATTERN_TIMEOUT_SECONDS
    declared = [d["name"] for d in definitions if d.get("name")]
    unknown = sorted(set(values) - set(declared))
    if unknown:
        raise ValueError(
            f"unknown parameter(s) {unknown}; this tool declares {declared or 'none'}"
        )
    resolved: dict[str, Any] = {}
    for definition in definitions:
        name = definition.get("name")
        if not name:
            continue
        value = values.get(name)
        if value is None:
            if "default" in definition and definition["default"] is not None:
                value = definition["default"]
            elif definition.get("required"):
                raise ValueError(f"required parameter '{name}' is missing")
            else:
                resolved[name] = ""
                continue
        type_name = definition.get("type")
        if type_name == "array":
            resolved[name] = _coerce_array(value, definition, name, deadline)
            continue
        if isinstance(value, list):
            raise ValueError(f"parameter '{name}' is a {type_name}, not an array")
        coerced = _coerce_scalar(value, type_name, name)
        _check_scalar(coerced, definition, name, deadline)
        resolved[name] = coerced
    return resolved


def bind_named_parameters(
    statement: str,
    values: dict[str, Any],
    definitions: list[dict[str, Any]] | None = None,
) -> tuple[str, list[Any]]:
    """Convert ``:name`` markers to ``?`` and return the ordered bind list.

    Markers inside single-quoted string literals are left alone; a name used
    twice is bound twice; a marker with no value is an error (so a typo in the
    YAML never reaches Db2 as literal text). An array value expands to one
    ``?`` per item (``IN (:ids)`` → ``IN (?, ?, ?)``), as the server does.
    """
    resolved = (
        validate_tool_parameters(values, definitions) if definitions else dict(values)
    )
    out: list[str] = []
    binds: list[Any] = []
    i, n = 0, len(statement)
    in_string = False
    while i < n:
        ch = statement[i]
        if ch == "'":
            in_string = not in_string
            out.append(ch)
            i += 1
            continue
        if (
            not in_string
            and ch == ":"
            and i + 1 < n
            and (statement[i + 1].isalpha() or statement[i + 1] == "_")
            and (i == 0 or statement[i - 1] != ":")
        ):
            j = i + 1
            while j < n and (statement[j].isalnum() or statement[j] == "_"):
                j += 1
            name = statement[i + 1 : j]
            if name not in resolved:
                raise ValueError(f"no value for parameter ':{name}'")
            value = resolved[name]
            if isinstance(value, list):
                binds.extend(value)
                out.append(", ".join("?" for _ in value))
            else:
                binds.append(value)
                out.append("?")
            i = j
            continue
        out.append(ch)
        i += 1
    return "".join(out), binds


@functools.lru_cache(maxsize=1)
def _tool_sources() -> dict[str, str]:
    """``tool name → YAML source file`` from the compiled ``toolsets.json``."""
    index = json.loads((PROJECT_TOOLS_DIR / "toolsets.json").read_text())
    sources: dict[str, str] = {}
    for toolset in index.values():
        source = toolset.get("source")
        for name in toolset.get("tools", []):
            sources.setdefault(name, source)
    return sources


def _parse_tools_yaml(text: str, origin: str) -> dict[str, dict[str, Any]]:
    """``tools:`` mapping from a YAML document; ``{}`` (logged) when it is not one.

    ``dispatch`` never raises, so a hand-edited file that no longer parses or a
    stored ``ibmi_tools`` string that is not a mapping reads as "no tools" and
    surfaces to the model as ``RUNTIME_TOOL_NOT_FOUND``.
    """
    # Refuses YAML aliases: an agent's owner can write ibmi_tools directly.
    from app.yaml_safe import load_no_aliases

    try:
        data = load_no_aliases(text)
    except (yaml.YAMLError, RecursionError) as exc:  # too deeply nested
        logger.warning("ibmi: tool YAML %s does not parse: %s", origin, exc)
        return {}
    if not isinstance(data, dict):
        logger.warning("ibmi: tool YAML %s is not a mapping", origin)
        return {}
    tools = data.get("tools")
    return dict(tools) if isinstance(tools, dict) else {}


@functools.lru_cache(maxsize=64)
def _load_tools_file(path: str) -> dict[str, dict[str, Any]]:
    return _parse_tools_yaml(Path(path).read_text(), path)


def _enabled(spec: dict[str, Any] | None) -> dict[str, Any] | None:
    """A spec with ``enabled: false`` is treated as absent, as the server does."""
    if spec and spec.get("enabled") is False:
        return None
    return spec or None


def find_yaml_tool(tool_name: str, caller: Any) -> dict[str, Any] | None:
    """Locate a YAML tool's spec: the calling agent's own tools, then the repo's.

    The agent's tools come from its own ``dependencies.ibmi_tools`` (the stored
    definition), never from the run's, which a caller can override.
    """
    inline = component_dependencies(caller).get("ibmi_tools")
    if isinstance(inline, str) and inline:
        spec = _enabled(
            _parse_tools_yaml(inline, "agent.dependencies.ibmi_tools").get(tool_name)
        )
        if spec:
            return spec
    source = _tool_sources().get(tool_name)
    if source:
        return _enabled(
            _load_tools_file(str(PROJECT_TOOLS_DIR / source)).get(tool_name)
        )
    return None


def is_write_tool(spec: Mapping[str, Any]) -> bool:
    """A YAML tool declared ``confirm: true`` changes data: it runs only
    through ``run_write_tool``, which pauses for approval."""
    return spec.get("confirm") is True


# ---------------------------------------------------------------------------
# Backend
# ---------------------------------------------------------------------------


# Toolkit methods that run a named YAML tool (their ``server_tool`` is the
# tool's name, which picks the agent's source).
_YAML_TOOL_LABELS = ("run_tool", "run_write_tool")
# Methods whose SQL comes from the model or a YAML statement: the lexical
# read-only gate applies to them. ``run_tool`` always passes it with no CALL;
# the others follow the connection's access, and ``all`` lifts it.
_GATED_LABELS = ("run_sql", *_YAML_TOOL_LABELS)


def _query_only(tool_name: str, sql: str) -> PreflightError | None:
    """Refuse a ``run_tool`` statement that is not one SELECT, WITH or VALUES,
    whatever the connection's access. The refusal tells the model that the
    agent's author must declare the tool a write: ``run_write_tool`` refuses
    a tool that is not declared one."""
    err = require_read_only_sql(sql)
    if err is None or err.code != PREFLIGHT_READ_ONLY_VIOLATION:
        return err
    if "first_token" in err.details:
        first = err.details["first_token"]
        why = f"its statement starts with {first!r}" if first else "it is empty"
    else:
        why = err.message.removeprefix("Read-only connection: ").rstrip(".")
    return PreflightError(
        code=err.code,
        message=(
            f"run_tool runs only one SELECT, WITH or VALUES statement, and "
            f"'{tool_name}' is not one ({why}). A tool that changes data or "
            "calls a procedure must be declared confirm: true by the agent's "
            "author; it then runs through run_write_tool, which asks the user "
            "to confirm each call. Tell the user."
        ),
        details={**err.details, "tool": tool_name},
    )


# Catalog listings capped at CATALOG_LIMIT rows (see build_builtin_call).
_CATALOG_TOOLS = ("list_schemas", "list_tables_in_schema")


class MapepireBackend(IBMiBackend):
    """Dispatch by running the statement in-process over Mapepire."""

    def __init__(
        self,
        *,
        request_timeout: float = 30.0,
        max_rows: int | None = None,
        pool_kwargs: Mapping[str, Any] | None = None,
    ) -> None:
        self._request_timeout = request_timeout
        self._max_rows = max_rows
        # Applied when a connection's pool is created (``mapepire.get_pool``).
        self._pool_kwargs = dict(pool_kwargs or {})

    def _build(
        self, server_tool: str, params: dict[str, Any], label: str, caller: Any
    ) -> tuple[str, list[Any]] | Envelope:
        if label in _YAML_TOOL_LABELS:
            spec = find_yaml_tool(server_tool, caller)
            if spec is None or not spec.get("statement"):
                return _error_envelope(
                    label,
                    RUNTIME_TOOL_NOT_FOUND,
                    f"YAML tool '{server_tool}' has no statement in the repo or agent tools",
                    source=Source.RUNTIME,
                )
            try:
                return bind_named_parameters(
                    str(spec["statement"]), params, list(spec.get("parameters") or [])
                )
            except ValueError as exc:
                # A parameter the model got wrong (or a YAML spec mistake): a
                # Python-side rejection before any round trip, so it carries
                # the PREFLIGHT_ prefix the model branches on.
                return _error_envelope(
                    label, PREFLIGHT_INVALID_INPUT, str(exc), source=Source.PREFLIGHT
                )
        call = build_builtin_call(server_tool, params)
        if call is None:
            return _error_envelope(
                label,
                RUNTIME_TOOL_NOT_FOUND,
                f"Mapepire backend has no mapping for server tool '{server_tool}'",
                source=Source.RUNTIME,
            )
        return call

    async def dispatch(
        self,
        server_tool: str,
        params: dict[str, Any],
        *,
        label: str,
        run_context: Any,
        agent: Any = None,
    ) -> Envelope:
        if agent is None:
            return _error_envelope(
                label,
                RUNTIME_CONNECTION_UNAVAILABLE,
                "IBM i tools run on the connection of the calling agent's "
                "source, and this call has no calling agent.",
                source=Source.RUNTIME,
            )
        built = self._build(server_tool, params, label, agent)
        if isinstance(built, Envelope):
            return built
        sql, binds = built
        metadata = getattr(run_context, "metadata", None)
        try:
            # Database reads and, on a cache miss, a vault reveal: off the loop.
            resolved = await asyncio.to_thread(
                resolve_target,
                agent,
                server_tool if label in _YAML_TOOL_LABELS else None,
                run_id=getattr(run_context, "run_id", None),
                marked=isinstance(metadata, dict)
                and bool(metadata.get(OVERRIDE_MARKER)),
            )
        except (
            SourceConnectionGone,
            OverrideConnectionGone,
            ConnectionOwnerDisabled,
            ShadowedAgent,
            ConnectionsError,
            VaultError,
            SubmitterInactive,
            ConnectionRequired,
            AgentNeedsConversion,
        ) as exc:
            return _error_envelope(
                label, RUNTIME_CONNECTION_UNAVAILABLE, str(exc), source=Source.RUNTIME
            )
        target = resolved.target
        record_call(
            resolved.source,
            target.name,
            resolved.connection_id,
            _ran_as(target),
            resolved.via,
            await asyncio.to_thread(caller_name),
        )
        # Read-only floor on the SQL that will actually run (the raw statement
        # for ``run_sql``, the bound YAML statement for the YAML tools — an
        # agent's inline YAML is not curated). ``run_tool`` pauses for no one,
        # and a YAML tool's ``confirm`` is its author's word, so it runs only
        # a query whatever the access; the others are confirmation-gated and
        # follow the connection's access.
        if label == "run_tool":
            err = _query_only(server_tool, sql)
        elif label in _GATED_LABELS and target.access != "all":
            err = require_read_only_sql(sql, allow_call=target.access == "read call")
        else:
            err = None
        if err is not None:
            return _stamp_connection(err.to_envelope(label), target, resolved.via)
        envelope = await self._execute(
            server_tool,
            params,
            label,
            sql,
            binds,
            target,
            getattr(run_context, "user_id", None),
        )
        return _stamp_connection(envelope, target, resolved.via)

    async def _execute(
        self,
        server_tool: str,
        params: dict[str, Any],
        label: str,
        sql: str,
        binds: list[Any],
        target: ConnectionTarget,
        user_id: str | None,
    ) -> Envelope:
        start = time.monotonic()
        # Keyed by connection and credential version, so a password or
        # certificate change opens a fresh pool.
        pool = get_pool(
            target.server,
            jdbc_options=target.jdbc_options,
            key=target.pool_key,
            lookup_as=target.owner,
            **self._pool_kwargs,
        )
        if server_tool == "describe_sql_object":
            cap = DESCRIBE_MAX_ROWS
        elif server_tool in _CATALOG_TOOLS:
            cap = CATALOG_LIMIT
        else:
            cap = self._max_rows or int(settings.tools.ibmi_max_rows)
        try:
            # One row past the cap, so that a result of exactly ``cap`` rows
            # reads as complete: Mapepire reports any exactly full page as not
            # done. The deadline rides on the call, not the pool: a pool
            # created by another toolkit instance still honours this toolkit's
            # request_timeout.
            # The result is charged to the person the run is for.
            owner = RESULT_OWNER.set(await _result_owner(user_id))
            try:
                result = await pool.execute(
                    sql,
                    binds or None,
                    max_rows=cap + 1,
                    page_size=min(PAGE_SIZE, cap + 1),
                    timeout=self._request_timeout,
                    # The envelope keeps the result, and its hold.
                    max_result_bytes=MAX_RESULT_BYTES,
                )
            finally:
                RESULT_OWNER.reset(owner)
        except MapepireResultTooLarge as exc:
            if exc.busy:
                advice = (
                    "The statement is fine and need not change: run it again "
                    "later, or ask for fewer columns or rows."
                )
            else:
                advice = (
                    "The statement is fine; ask for less: select fewer "
                    "columns, or fewer rows (WHERE, FETCH FIRST n ROWS ONLY)."
                )
            return _error_envelope(
                label,
                RUNTIME_RESULT_TOO_LARGE,
                f"{exc}. {advice}",
                source=Source.RUNTIME,
                elapsed_ms=elapsed_ms_since(start),
                details={"retry_later": exc.busy},
            )
        except MapepireQueryError as exc:
            details = {
                k: v
                for k, v in (("sql_rc", exc.sql_rc), ("sql_state", exc.sql_state))
                if v is not None
            }
            return _error_envelope(
                label,
                "SQL_ERROR",
                str(exc),
                source=Source.MAPEPIRE,
                elapsed_ms=elapsed_ms_since(start),
                details=details or None,
            )
        except MapepireTimeoutError as exc:
            return _error_envelope(
                label,
                RUNTIME_MAPEPIRE_TIMEOUT,
                str(exc),
                source=Source.RUNTIME,
                elapsed_ms=elapsed_ms_since(start),
            )
        except MapepireAuthError as exc:
            return _error_envelope(
                label,
                RUNTIME_MAPEPIRE_AUTH_FAILED,
                f"{exc}. Check the connection's IBM i user and password.",
                source=Source.RUNTIME,
                elapsed_ms=elapsed_ms_since(start),
            )
        except MapepireCertificateError as exc:
            return _error_envelope(
                label,
                RUNTIME_MAPEPIRE_UNREACHABLE,
                f"{exc}. If the IBM i renewed its certificate, re-pin it: ixora "
                f"connections update {target.name} --trust-new-certificate",
                source=Source.RUNTIME,
                elapsed_ms=elapsed_ms_since(start),
            )
        except MapepireLookupBusy:
            # Its text names the host and whose lookup ran: the caller need
            # not be the connection's owner, so it says only to try again.
            return _error_envelope(
                label,
                RUNTIME_MAPEPIRE_UNREACHABLE,
                f"Could not open a job on connection {target.name}: {LOOKUP_BUSY}.",
                source=Source.RUNTIME,
                elapsed_ms=elapsed_ms_since(start),
            )
        except MapepireConnectionError as exc:
            # The owner may point the connection's host name at any address:
            # why it failed (refused, no such host, TLS, an HTTP status) would
            # map the API's network, so only the server log has it.
            logger.warning(
                "ibmi: could not reach the IBM i of %s: %.300r", target.name, str(exc)
            )
            return _error_envelope(
                label,
                RUNTIME_MAPEPIRE_UNREACHABLE,
                f"Could not reach the IBM i of connection {target.name} at its "
                "stored address (the server log has the reason). Check that the "
                "IBM i is up and runs the Mapepire daemon: ixora connections "
                f"check {target.name}",
                source=Source.RUNTIME,
                elapsed_ms=elapsed_ms_since(start),
            )
        # Fewer rows than asked for means the cursor ran out; the extra row
        # means more exist, and it is dropped.
        result.is_done = len(result.data) <= cap
        result.data = result.data[:cap]
        return _success_envelope(
            label, server_tool, params, result, elapsed_ms_since(start)
        )


async def _result_owner(user_id: str | None) -> str | None:
    """The person a call's results are charged to (mapepire's RESULT_OWNER),
    with a service account standing for its owner: the request's principal,
    or the submitter of the queued run. A run nobody started (agno's
    authority says a schedule fired it, or it runs a Company Task or Routine)
    is charged to the person who owns that schedule, Task or Routine: the
    run's ``user_id``, which agno sets to the owner (the schedule's, or the
    Task's creator), never to what a caller sends. ``None`` when no active
    person owns the run: all such runs share one share."""
    from agno.run.authorization import current_authorization

    def owner() -> Principal | None:
        principal = acting_principal()
        if principal is None and user_id and unattended(current_authorization()):
            principal = submitter(user_id)
        return principal

    try:
        # Outside a request this reads the database: off the loop.
        principal = await asyncio.to_thread(owner)
    except SubmitterInactive:
        return None
    return None if principal is None else str(principal.id)


def _ran_as(target: ConnectionTarget) -> str:
    """``USER@SYSTEM``: the login a call ran as."""
    return f"{target.user}@{target.system_name or target.server.host}"


def _stamp_connection(
    envelope: Envelope, target: ConnectionTarget, via: Via
) -> Envelope:
    """Record which user profile, on which system, through which connection
    (``agent``: the agent's source; ``override``: a connection the run's
    caller named; ``explore``: the caller exploring as one of their own
    connections), ran it."""
    meta = envelope.setdefault("meta", {})
    meta["ran_as"] = _ran_as(target)
    meta["connection"] = target.name
    meta["via"] = via
    return envelope


# ---------------------------------------------------------------------------
# Exploration
# ---------------------------------------------------------------------------

# Pool of an exploration job: separate from the connection's agent pool, two jobs
# at most, none kept open idle, and a short wait for a free job so that the
# server answers RUNTIME_MAPEPIRE_TIMEOUT before the CLI's 60 s client timeout.
EXPLORE_POOL: Mapping[str, Any] = {
    "max_size": 2,
    "min_idle": 0,
    "acquire_timeout": 10.0,
}
# The toolkit methods exploration may call; run_cl, run_write_tool, and anything
# else are refused before any round trip.
_EXPLORE_LABELS = frozenset(
    {
        "list_schemas",
        "list_tables",
        "list_columns",
        "list_related",
        "describe",
        "validate_sql",
        "run_sql",
        "discover_services",
        "run_tool",
    }
)


class ExploreBackend(MapepireBackend):
    """Runs toolkit calls on one connection outside any agent run (``ixora explore``).

    The target comes from ``ConnectionsService.explore_target`` (JDBC access at most
    ``read call``, its own pool key). No profile resolution: there is no agent. SQL
    that comes from the caller (``run_sql``, the bound ``run_tool`` statement) passes
    :func:`require_explore_sql` whatever the connection's access.
    """

    def __init__(
        self,
        target: ConnectionTarget,
        *,
        request_timeout: float,
        max_rows: int | None = None,
    ) -> None:
        super().__init__(
            request_timeout=request_timeout, max_rows=max_rows, pool_kwargs=EXPLORE_POOL
        )
        self._target = target

    async def dispatch(
        self,
        server_tool: str,
        params: dict[str, Any],
        *,
        label: str,
        run_context: Any,
        agent: Any = None,
    ) -> Envelope:
        if label not in _EXPLORE_LABELS:
            return _error_envelope(
                label,
                PREFLIGHT_TOOL_NOT_IN_SCOPE,
                f"{label} is not an exploration operation",
                source=Source.PREFLIGHT,
            )
        if label == "validate_sql":
            # Parse as the connection names objects (LIB/FILE under naming=system).
            params = {
                **params,
                "naming": self._target.jdbc_options.get("naming", "sql"),
            }
        built = self._build(server_tool, params, label, agent)
        if isinstance(built, Envelope):
            return built
        sql, binds = built
        if label in _GATED_LABELS:
            err = require_explore_sql(sql)
            if err is not None:
                return err.to_envelope(label)
        return await self._execute(
            server_tool,
            params,
            label,
            sql,
            binds,
            self._target,
            getattr(run_context, "user_id", None),
        )

    def stamp(self, envelope: Envelope) -> Envelope:
        """Record the connection that explored (``meta.via = "explore"``)."""
        return _stamp_connection(envelope, self._target, "explore")


def _success_envelope(
    label: str,
    server_tool: str,
    params: dict[str, Any],
    result: QueryResult,
    elapsed_ms: float,
) -> Envelope:
    """Shape a QueryResult like the MCP path does for the same server tool."""
    rows = [r for r in result.data if isinstance(r, dict)]
    meta: dict[str, Any] = {
        "executionTime": result.execution_time,
        "columns": [c.model_dump(exclude_none=True) for c in result.metadata.columns]
        if result.metadata
        else [],
    }
    if result.metadata and result.metadata.job:
        meta["job"] = result.metadata.job
    if not result.is_done:
        meta["truncated"] = True
        meta["note"] = (
            f"Result truncated at {len(result.data)} rows. Narrow the query "
            "(WHERE / FETCH FIRST n ROWS ONLY) to see the rest."
        )
    if result.output_parms:
        meta["output_parms"] = result.output_parms

    data: Any
    if server_tool == "describe_sql_object":
        # Legacy describe shape: the DDL plus the echoed object identity, no
        # ``data`` array and no row count (matches MCPToolPayload.body).
        ddl = "\n".join(str(r["SRCDTA"]) for r in rows if r.get("SRCDTA"))
        if not ddl:
            return _error_envelope(
                label,
                "SQL_ERROR",
                "No DDL generated: the object may not exist or the object_type "
                "does not match (e.g. a VIEW described as TABLE).",
                source=Source.MAPEPIRE,
                elapsed_ms=elapsed_ms,
                details={
                    k: params.get(k)
                    for k in ("object_name", "object_library", "object_type")
                },
            )
        data = {
            "sql": ddl,
            "object_name": params.get("object_name"),
            "object_library": params.get("object_library") or "QSYS2",
            "object_type": params.get("object_type") or "TABLE",
        }
    else:
        if server_tool in ("get_table_columns", "get_related_objects"):
            rows = [{k: v for k, v in r.items() if v is not None} for r in rows]
        data = rows
        meta["rows"] = len(rows)
        if result.update_count is not None and result.update_count >= 0:
            meta["update_count"] = result.update_count

    envelope = Envelope(
        {
            "ok": True,
            "command": label,
            "data": data,
            "meta": meta,
            "ixora": {
                "tool": label,
                "elapsed_ms": round(elapsed_ms, 2),
                "source": Source.MAPEPIRE,
            },
        }
    )
    # The envelope keeps the rows now, and with them their share of the memory
    # budget: agno keeps it until the model turn's last tool call returns.
    envelope.hold = result.hold
    return envelope
