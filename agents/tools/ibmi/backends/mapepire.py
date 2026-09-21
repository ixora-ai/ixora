"""Mapepire execution backend — runs IBM i tool calls in-process.

Prototype of the "executor lives in the API" design: instead of forwarding the
MCP-shaped call to ``ibmi-mcp-server`` (:mod:`.mcp`) or shelling out to the
``ibmi`` binary (:mod:`.cli`), this backend speaks the Mapepire WebSocket
protocol directly from the AgentOS process (:mod:`mapepire`). The tool
*schema* is unchanged — the toolkit's preflight/scope/HITL prologue still runs
first and the Envelope on the way out has the same shape — only the transport
moves in-process.

What this module owns:

1. **Credentials** — the per-request connection in ``ibmi`` auth mode
   (``mcp_ibmi_credentials`` contextvar), else the stack's ``DB2i_*`` env.
2. **Call → SQL** — the builtin server tools (``execute_sql``, ``validate_query``,
   ``list_schemas``, ``list_tables_in_schema``, ``get_table_columns``,
   ``describe_sql_object``) re-expressed as the catalog SQL the server runs;
   YAML tools (``run_tool``) bound from their ``statement`` with ``:name``
   markers converted to positional ``?`` binds.
3. **QueryResult → Envelope** — success/failure normalized to the shared shape.

SECURITY: no value is ever interpolated into SQL here — every caller-supplied
value travels as a bind parameter. The only string assembly is of fixed SQL
fragments (the ``list_schemas`` WHERE clause).
"""

from __future__ import annotations

import functools
import json
import logging
import os
import time
from pathlib import Path
from typing import Any

import yaml

from agents.config import PROJECT_TOOLS_DIR
from auth.context import MCP_AUTH_MODE, mcp_ibmi_credentials
from config import settings
from mapepire import (
    DaemonServer,
    MapepireAuthError,
    MapepireConnectionError,
    MapepireQueryError,
    MapepireTimeoutError,
    QueryResult,
    get_pool,
)

from ..envelope import (
    RUNTIME_MAPEPIRE_AUTH_FAILED,
    RUNTIME_MAPEPIRE_TIMEOUT,
    RUNTIME_MAPEPIRE_UNREACHABLE,
    RUNTIME_MCP_INVALID_PARAMS,
    RUNTIME_MCP_TOOL_NOT_FOUND,
    Envelope,
    Source,
    _error_envelope,
    elapsed_ms_since,
)
from ..preflight import require_read_only_sql
from .base import IBMiBackend

logger = logging.getLogger(__name__)

# Row ceilings. Catalog listings mirror the server tools' page size; general
# statements are capped so a runaway SELECT cannot flood the model context.
CATALOG_LIMIT = 100
MAX_ROWS = 500
PAGE_SIZE = 500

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

_PARSE_STATEMENT = (
    "SELECT * FROM TABLE(QSYS2.PARSE_STATEMENT("
    "SQL_STATEMENT => ?, NAMING => '*SQL', DECIMAL_POINT => '*PERIOD', "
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
        return _PARSE_STATEMENT, [_strip_terminator(str(params["sql_statement"]))]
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
            CATALOG_LIMIT,
        ]
    if server_tool == "list_tables_in_schema":
        table_filter = params.get("table_filter") or "*ALL"
        return _LIST_TABLES, [
            params["schema_name"],
            table_filter,
            table_filter,
            0,
            CATALOG_LIMIT,
        ]
    if server_tool == "get_table_columns":
        return _TABLE_COLUMNS, [params["schema_name"], params["table_name"]]
    if server_tool == "describe_sql_object":
        return _GENERATE_SQL, [
            params["object_name"],
            params.get("object_library") or "QSYS2",
            params.get("object_type") or "TABLE",
        ]
    return None


# ---------------------------------------------------------------------------
# YAML tools → SQL (``:name`` → ``?`` with YAML-declared defaults / types)
# ---------------------------------------------------------------------------


def _coerce(value: Any, type_name: str | None, name: str) -> Any:
    try:
        if type_name == "integer":
            return int(value)
        if type_name == "float":
            return float(value)
        if type_name == "boolean":
            if isinstance(value, str):
                return value.strip().lower() in ("true", "1", "yes")
            return bool(value)
        if type_name == "string":
            return str(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"parameter '{name}' is not a valid {type_name}: {value!r}"
        ) from exc
    return value


def _resolve_values(
    values: dict[str, Any], definitions: list[dict[str, Any]]
) -> dict[str, Any]:
    """Apply YAML defaults / required / type coercion to the supplied values."""
    resolved = dict(values)
    for definition in definitions:
        name = definition.get("name")
        if not name:
            continue
        if resolved.get(name) is None:
            if "default" in definition:
                resolved[name] = definition["default"]
            elif definition.get("required"):
                raise ValueError(f"required parameter '{name}' is missing")
            else:
                continue
        resolved[name] = _coerce(resolved[name], definition.get("type"), name)
    return resolved


def bind_named_parameters(
    statement: str,
    values: dict[str, Any],
    definitions: list[dict[str, Any]] | None = None,
) -> tuple[str, list[Any]]:
    """Convert ``:name`` markers to ``?`` and return the ordered bind list.

    Markers inside single-quoted string literals are left alone; a name used
    twice is bound twice; a marker with no value is an error (so a typo in the
    YAML never reaches Db2 as literal text).
    """
    resolved = _resolve_values(values, definitions or [])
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
            binds.append(resolved[name])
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


@functools.lru_cache(maxsize=64)
def _load_tools_file(path: str) -> dict[str, dict[str, Any]]:
    data = yaml.safe_load(Path(path).read_text()) or {}
    return dict(data.get("tools") or {})


def find_yaml_tool(tool_name: str, run_context: Any) -> dict[str, Any] | None:
    """Locate a YAML tool's spec: the run's own tools first, then the repo's."""
    deps = getattr(run_context, "dependencies", None) if run_context else None
    if isinstance(deps, dict):
        inline = deps.get("ibmi_tools")
        if isinstance(inline, str) and inline:
            data = yaml.safe_load(inline) or {}
            spec = (data.get("tools") or {}).get(tool_name)
            if spec:
                return spec
        tools_dir = deps.get("ibmi_tools_dir")
        if isinstance(tools_dir, str) and Path(tools_dir).is_dir():
            for path in sorted(Path(tools_dir).glob("*.y*ml")):
                spec = _load_tools_file(str(path)).get(tool_name)
                if spec:
                    return spec
    source = _tool_sources().get(tool_name)
    if source:
        return _load_tools_file(str(PROJECT_TOOLS_DIR / source)).get(tool_name)
    return None


# ---------------------------------------------------------------------------
# Credentials
# ---------------------------------------------------------------------------


def resolve_server() -> DaemonServer | None:
    """The IBM i to talk to: the routed per-request connection, else ``DB2i_*``."""
    creds = mcp_ibmi_credentials.get() if MCP_AUTH_MODE == "ibmi" else None
    if creds:
        return DaemonServer(
            host=creds["host"],
            port=int(creds.get("port") or 8076),
            user=creds["user"],
            password=creds["password"],
        )
    host, user, password = (
        os.environ.get("DB2i_HOST"),
        os.environ.get("DB2i_USER"),
        os.environ.get("DB2i_PASS"),
    )
    if not (host and user and password):
        return None
    # compose.yaml and the ixora-cli template both name the port DB2_PORT.
    port = os.environ.get("DB2_PORT") or os.environ.get("DB2i_PORT") or 8076
    return DaemonServer(host=host, port=int(port), user=user, password=password)


# ---------------------------------------------------------------------------
# Backend
# ---------------------------------------------------------------------------


class MapepireBackend(IBMiBackend):
    """Dispatch by running the statement in-process over Mapepire."""

    def __init__(
        self,
        *,
        request_timeout: float = 30.0,
        max_pool_size: int = 4,
        max_rows: int = MAX_ROWS,
    ) -> None:
        self._request_timeout = request_timeout
        self._max_pool_size = max_pool_size
        self._max_rows = max_rows

    def _build(
        self, server_tool: str, params: dict[str, Any], label: str, run_context: Any
    ) -> tuple[str, list[Any]] | Envelope:
        if label == "run_tool":
            spec = find_yaml_tool(server_tool, run_context)
            if spec is None or not spec.get("statement"):
                return _error_envelope(
                    label,
                    RUNTIME_MCP_TOOL_NOT_FOUND,
                    f"YAML tool '{server_tool}' has no statement in the repo or agent tools",
                    source=Source.RUNTIME,
                )
            try:
                return bind_named_parameters(
                    str(spec["statement"]), params, list(spec.get("parameters") or [])
                )
            except ValueError as exc:
                return _error_envelope(
                    label, RUNTIME_MCP_INVALID_PARAMS, str(exc), source=Source.RUNTIME
                )
        call = build_builtin_call(server_tool, params)
        if call is None:
            return _error_envelope(
                label,
                RUNTIME_MCP_TOOL_NOT_FOUND,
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
    ) -> Envelope:
        start = time.monotonic()
        server = resolve_server()
        if server is None:
            return _error_envelope(
                label,
                RUNTIME_MAPEPIRE_UNREACHABLE,
                "No IBM i credentials: set DB2i_HOST/DB2i_USER/DB2i_PASS or route a "
                "connection (ibmi auth mode)",
                source=Source.RUNTIME,
            )
        built = self._build(server_tool, params, label, run_context)
        if isinstance(built, Envelope):
            return built
        sql, binds = built
        # Read-only floor on the SQL that will actually run. ``run_sql`` was
        # already gated on the raw statement; ``run_tool`` is gated here on the
        # bound YAML statement (an agent's inline YAML is not curated).
        if label in ("run_sql", "run_tool") and settings.tools.ibmi_read_only:
            err = require_read_only_sql(sql)
            if err is not None:
                return err.to_envelope(label)
        pool = get_pool(
            server,
            jdbc_options=settings.tools.jdbc_options or None,
            max_size=self._max_pool_size,
            request_timeout=self._request_timeout,
        )
        try:
            result = await pool.execute(
                sql, binds or None, max_rows=self._max_rows, page_size=PAGE_SIZE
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
        except MapepireConnectionError as exc:
            return _error_envelope(
                label,
                RUNTIME_MAPEPIRE_UNREACHABLE,
                str(exc),
                source=Source.RUNTIME,
                elapsed_ms=elapsed_ms_since(start),
            )
        return _success_envelope(
            label, server_tool, params, result, elapsed_ms_since(start)
        )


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
    if result.output_parms:
        meta["output_parms"] = result.output_parms

    data: Any
    if server_tool == "describe_sql_object":
        # Legacy describe shape: the DDL plus the echoed object identity, no
        # ``data`` array and no row count (matches MCPToolPayload.body).
        ddl = "\n".join(str(r["SRCDTA"]) for r in rows if r.get("SRCDTA"))
        data = {
            "sql": ddl,
            "object_name": params.get("object_name"),
            "object_library": params.get("object_library") or "QSYS2",
            "object_type": params.get("object_type") or "TABLE",
        }
    else:
        if server_tool == "get_table_columns":
            rows = [{k: v for k, v in r.items() if v is not None} for r in rows]
        data = rows
        meta["rows"] = len(rows)
        if result.update_count is not None and result.update_count >= 0:
            meta["update_count"] = result.update_count

    return Envelope(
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
