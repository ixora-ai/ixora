"""MCP result parser.

:func:`_parse_mcp_result` turns an MCP ``CallToolResult`` (the object
returned by ``ClientSession.call_tool``) into a canonical
:class:`Envelope`. The ``ibmi-mcp-server`` reports failures three ways
and the parser must handle all of them:

1. JSON-RPC ``error`` — surfaces as an exception from ``call_tool`` and
   is handled by the caller (:meth:`IBMiToolkit._dispatch`), not here.
2. ``result.isError is True`` — a tool-level/unhandled error; the body
   carries ``{code, message}``.
3. ``result.structuredContent.success is False`` — a domain failure on
   an otherwise-OK call (e.g. ``describe_sql_object`` on a non-DDL
   object). ``isError`` is *absent* in this case — never key off
   ``isError is False`` to decide success.
"""

from __future__ import annotations

import json
from typing import Any

from .envelope import (
    ENVELOPE_MISSING_OK,
    ENVELOPE_PARSE_FAILURE,
    RUNTIME_MCP_TOOL_NOT_FOUND,
    Envelope,
    _error_envelope,
)


def _text_content(result: Any) -> str:
    """Concatenate the ``text`` of every text content block."""
    blocks = getattr(result, "content", None) or []
    parts = [t for b in blocks if (t := getattr(b, "text", None))]
    return "\n".join(parts)


def _map_error_code(raw: Any) -> str:
    """Map a server / JSON-RPC error code to a canonical envelope code.

    ``-32602`` (invalid params / tool not registered) becomes
    :data:`RUNTIME_MCP_TOOL_NOT_FOUND`. Other server codes pass through
    unchanged so the LLM can still see ``SQL_ERROR``/``-32010``/etc.
    """
    s = str(raw) if raw is not None else ""
    if s == "-32602":
        return RUNTIME_MCP_TOOL_NOT_FOUND
    return s or ENVELOPE_MISSING_OK


def _mcp_success_envelope(
    tool_name: str, structured: Any, *, elapsed_ms: float
) -> Envelope:
    """Build a success Envelope from a tool's ``structuredContent`` payload."""
    if isinstance(structured, dict):
        raw_meta = structured.get("metadata") or {}
        if "data" in structured:
            data: Any = structured["data"]
        else:
            data = {
                k: v for k, v in structured.items() if k not in ("success", "metadata")
            }
    else:
        data, raw_meta = structured, {}
    meta = dict(raw_meta) if isinstance(raw_meta, dict) else {}
    if "rowCount" in meta and "rows" not in meta:
        meta["rows"] = meta["rowCount"]
    return Envelope(
        {
            "ok": True,
            "command": tool_name,
            "data": data,
            "meta": meta,
            "ixora": {
                "tool": tool_name,
                "elapsed_ms": round(elapsed_ms, 2),
                "source": "mcp",
            },
        }
    )


def _error_from_structured(
    tool_name: str, sc: dict[str, Any], *, elapsed_ms: float
) -> Envelope:
    """Build a failure Envelope from a ``{success: false, error: {...}}`` body."""
    raw_err = sc.get("error")
    err: dict[str, Any] = raw_err if isinstance(raw_err, dict) else {}
    code = err.get("code", sc.get("code"))
    message = err.get("message") or sc.get("message") or "MCP tool reported failure"
    raw_details = err.get("details")
    details = raw_details if isinstance(raw_details, dict) else None
    return _error_envelope(
        tool_name,
        _map_error_code(code),
        str(message),
        source="mcp",
        elapsed_ms=elapsed_ms,
        details=details,
    )


def _parse_mcp_result(
    result: Any,
    tool_name: str,
    elapsed_ms: float,
) -> tuple[Envelope, str | None]:
    """Parse a ``CallToolResult`` into an Envelope.

    Returns ``(envelope, parse_error_code_or_None)``. A call failed when
    ANY of: ``isError is True``, or ``structuredContent.success is
    False``. Missing ``isError`` means *not an error* (it defaults to
    ``False``).
    """
    if getattr(result, "isError", False):
        sc = getattr(result, "structuredContent", None) or {}
        if isinstance(sc, dict) and ("error" in sc or "code" in sc):
            return _error_from_structured(tool_name, sc, elapsed_ms=elapsed_ms), None
        message = _text_content(result) or "MCP tool returned an error"
        return (
            _error_envelope(
                tool_name,
                _map_error_code(sc.get("code") if isinstance(sc, dict) else None),
                message,
                source="mcp",
                elapsed_ms=elapsed_ms,
            ),
            None,
        )

    sc = getattr(result, "structuredContent", None)
    if isinstance(sc, dict):
        if sc.get("success") is False:
            return _error_from_structured(tool_name, sc, elapsed_ms=elapsed_ms), None
        return _mcp_success_envelope(tool_name, sc, elapsed_ms=elapsed_ms), None

    # No structuredContent — fall back to the text content block.
    text = _text_content(result).strip()
    if not text:
        return _mcp_success_envelope(
            tool_name, {"data": None}, elapsed_ms=elapsed_ms
        ), None
    try:
        payload = json.loads(text)
    except (ValueError, TypeError):
        return (
            _error_envelope(
                tool_name,
                ENVELOPE_PARSE_FAILURE,
                "MCP tool output was not valid JSON",
                source="runtime",
                elapsed_ms=elapsed_ms,
                details={"text": text[:500]},
            ),
            ENVELOPE_PARSE_FAILURE,
        )
    if isinstance(payload, dict) and payload.get("success") is False:
        return _error_from_structured(tool_name, payload, elapsed_ms=elapsed_ms), None
    structured = payload if isinstance(payload, dict) else {"data": payload}
    return _mcp_success_envelope(tool_name, structured, elapsed_ms=elapsed_ms), None
