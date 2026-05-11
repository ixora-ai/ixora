"""
Dashboard Router
================

REST API backing the IBM i dashboard frontend.

Charts in ``session_state["dashboard"]`` carry SQL strings only. The frontend
POSTs each chart's SQL to ``POST /dashboard/query``; this router runs it
read-only against the request's IBM i system (via the ibmi-mcp-server
``execute_sql`` tool) and returns rows as JSON.

Mounted on the base FastAPI app *before* ``create_agent_os(...)`` so it
inherits the API-key auth middleware, CORS, and ``request.state`` (including
the per-request resolved MCP token when ``MCP_AUTH_MODE=ibmi``).
"""

from __future__ import annotations

import datetime as _dt
import decimal as _dec
import json
import logging
import re
import time
import uuid as _uuid
from typing import Any

from agno.tools.mcp import MCPTools
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from agents.utils.toolsets import ixora_tools

logger = logging.getLogger(__name__)

# Auth-optional, like the AgentOS run endpoints: when AUTH_ENABLED=true the
# global APIKeyAuthMiddleware gates every request; when it's off (local dev)
# this endpoint is open, consistent with /teams/{id}/runs which can run SQL
# through the agent anyway. (Read-only SELECT/WITH/VALUES only — see below.)
dashboard_router = APIRouter(
    prefix="/dashboard",
    tags=["dashboard"],
)

QUERY_ROW_LIMIT = 10_000

# Statement keywords we allow as the leading token of a read-only query.
_READ_ONLY_LEADERS = frozenset({"SELECT", "WITH", "VALUES"})

# Strip a leading `--` line comment or `/* ... */` block comment.
_LINE_COMMENT = re.compile(r"^\s*--[^\n]*\n", re.MULTILINE)
_BLOCK_COMMENT = re.compile(r"^\s*/\*.*?\*/", re.DOTALL)


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------


class QueryRequest(BaseModel):
    sql: str
    session_id: str | None = None
    chart_id: str | None = None
    limit: int = Field(default=QUERY_ROW_LIMIT, ge=1, le=QUERY_ROW_LIMIT)


class QueryResponse(BaseModel):
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    truncated: bool
    elapsed_ms: int


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _strip_leading_comments(sql: str) -> str:
    """Remove leading line/block comments and whitespace from a SQL string."""
    prev = None
    while prev != sql:
        prev = sql
        sql = sql.lstrip()
        sql = _LINE_COMMENT.sub("", sql, count=1)
        sql = _BLOCK_COMMENT.sub("", sql, count=1)
    return sql.lstrip()


def _ensure_read_only(sql: str) -> str:
    """Validate ``sql`` is a single read-only statement; return it normalized.

    Raises HTTPException(400) if the leading keyword is not SELECT/WITH/VALUES.
    """
    normalized = sql.strip().rstrip(";").strip()
    if not normalized:
        raise HTTPException(status_code=400, detail="Empty SQL.")
    head = _strip_leading_comments(normalized)
    first_kw = re.match(r"[A-Za-z]+", head)
    if not first_kw or first_kw.group(0).upper() not in _READ_ONLY_LEADERS:
        raise HTTPException(
            status_code=400,
            detail="Only read-only SELECT/WITH/VALUES queries are allowed.",
        )
    return normalized


def _json_safe(value: Any) -> Any:
    """Coerce a single cell value to a JSON-native type."""
    if isinstance(value, (_dt.datetime, _dt.date, _dt.time)):
        return value.isoformat()
    if isinstance(value, _dec.Decimal):
        return float(value)
    if isinstance(value, _uuid.UUID):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    return value


def _json_safe_rows(rows: list[list[Any]]) -> list[list[Any]]:
    """Coerce non-JSON-native types (datetime, Decimal, UUID, bytes) in rows."""
    return [[_json_safe(v) for v in row] for row in rows]


def _extract_embedded_json(text: str) -> Any | None:
    """Pull the first parseable JSON array/object embedded in a text blob.

    ibmi-mcp-server's ``execute_sql`` returns a human-readable string like
    ``"SQL query executed successfully.\\n\\nRows returned: 5\\n
    Execution time: 654ms\\n\\nResults:\\n[ {..}, {..} ]"`` — the rows are a
    JSON array tacked onto the end. Returns the decoded JSON, or ``None``.
    """
    for opener, closer in (("[", "]"), ("{", "}")):
        start = text.find(opener)
        end = text.rfind(closer)
        if start != -1 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                pass
    m = re.search(r"[\[{]", text)
    if m:
        try:
            obj, _ = json.JSONDecoder().raw_decode(text[m.start() :])
            return obj
        except json.JSONDecodeError:
            pass
    return None


def _parse_execute_sql_result(raw: Any) -> tuple[list[str], list[list[Any]]]:
    """Parse the ibmi-mcp-server ``execute_sql`` result into (columns, rows).

    The Agno MCPTools wrapper hands us the tool's text content. ibmi-mcp-server
    may return JSON (``{"success": true, "data": [...]}`` or a bare list of row
    dicts), or — more commonly — a human-readable blob with a JSON ``Results:``
    array appended. We tolerate all of those, plus an explicit ``{columns,
    rows}`` object.
    """
    payload: Any = raw
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return [], []
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            # Not pure JSON — likely the human-readable execute_sql blob.
            embedded = _extract_embedded_json(text)
            if embedded is not None:
                payload = embedded
            elif re.search(r"rows?\s+returned:?\s*0|\bno\s+rows\b", text, re.I):
                return [], []
            elif re.search(r"\bexecuted successfully\b|\bsuccess\b", text, re.I):
                return [], []  # succeeded, but nothing parseable to render
            else:
                raise HTTPException(status_code=400, detail=text) from exc

    # An explicit error object.
    if isinstance(payload, dict):
        if payload.get("success") is False or payload.get("error"):
            msg = payload.get("error") or payload.get("message") or str(payload)
            raise HTTPException(status_code=400, detail=str(msg))
        # Explicit {columns, rows}
        if "columns" in payload and "rows" in payload:
            cols = [str(c) for c in payload["columns"]]
            rows = [list(r) for r in payload["rows"]]
            return cols, rows
        # {data: [ {col: val}, ... ]}
        data = payload.get("data")
        if data is not None:
            return _rows_from_dicts(data)
        # A single-object result.
        return _rows_from_dicts([payload])

    if isinstance(payload, list):
        return _rows_from_dicts(payload)

    raise HTTPException(
        status_code=400, detail=f"Unexpected execute_sql result: {payload!r}"
    )


def _rows_from_dicts(data: Any) -> tuple[list[str], list[list[Any]]]:
    """Build (columns, rows) from a list of row dicts (or list of lists)."""
    if not isinstance(data, list):
        raise HTTPException(status_code=400, detail="execute_sql 'data' is not a list.")
    if not data:
        return [], []
    first = data[0]
    if isinstance(first, dict):
        columns: list[str] = []
        for row in data:
            if isinstance(row, dict):
                for k in row:
                    if k not in columns:
                        columns.append(str(k))
        rows = [
            [row.get(c) if isinstance(row, dict) else None for c in columns]
            for row in data
        ]
        return columns, rows
    if isinstance(first, (list, tuple)):
        width = max(len(r) for r in data)
        columns = [f"col_{i}" for i in range(width)]
        rows = [list(r) for r in data]
        return columns, rows
    # Scalar rows.
    return ["value"], [[v] for v in data]


async def _run_execute_sql(sql: str) -> Any:
    """Run ``execute_sql(sql=...)`` against the request's IBM i system via MCP.

    Builds a fresh ``ixora_tools`` instance scoped to ``execute_sql`` only,
    connects (picking up the per-request MCP auth headers via the contextvars
    set by the auth middleware), invokes the tool, and closes the connection.
    """
    tools = ixora_tools(include_tools=["execute_sql"])
    if not isinstance(tools, MCPTools):
        # IXORA_CLI_MODE — no MCP server in the path. Not wired here yet.
        raise HTTPException(
            status_code=501,
            detail="dashboard /query is not supported in IXORA_CLI_MODE.",
        )
    await tools.connect()
    try:
        fn = tools.functions.get("execute_sql")
        if fn is None or fn.entrypoint is None:
            raise HTTPException(
                status_code=503,
                detail="execute_sql tool unavailable (MCP not connected).",
            )
        result = await fn.entrypoint(sql=sql)
    finally:
        try:
            await tools.close()
        except Exception:  # noqa: BLE001
            logger.debug("dashboard_router: MCP tools close error", exc_info=True)
    # Agno wraps tool output in a ToolResult — unwrap .content if present.
    content = getattr(result, "content", result)
    return content


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@dashboard_router.post("/query", response_model=QueryResponse)
async def query(req: QueryRequest) -> QueryResponse:
    """Run a read-only SQL query against the request's IBM i system.

    The auth middleware has already resolved the request's IBM i connection
    (when ``MCP_AUTH_MODE=ibmi``) and set the MCP token contextvars, so the
    ``ixora_tools`` connection below picks up the right credentials.
    """
    sql = _ensure_read_only(req.sql)

    start = time.perf_counter()
    try:
        raw = await _run_execute_sql(sql)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    columns, all_rows = _parse_execute_sql_result(raw)
    truncated = len(all_rows) > req.limit
    rows = _json_safe_rows([list(r) for r in all_rows[: req.limit]])
    elapsed_ms = int((time.perf_counter() - start) * 1000)
    return QueryResponse(
        columns=columns,
        rows=rows,
        row_count=len(rows),
        truncated=truncated,
        elapsed_ms=elapsed_ms,
    )
