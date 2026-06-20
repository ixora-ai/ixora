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
import re
from typing import Any

from .envelope import (
    ENVELOPE_MISSING_OK,
    ENVELOPE_PARSE_FAILURE,
    RUNTIME_MCP_INVALID_PARAMS,
    RUNTIME_MCP_TOOL_ERROR,
    RUNTIME_MCP_TOOL_NOT_FOUND,
    Envelope,
    _error_envelope,
)

# JSON-RPC / server error codes embedded in an isError text body, e.g.
# "MCP error -32602: Input validation error". The structuredContent is null
# for these, so the code lives only in the message text.
_JSONRPC_CODE_RE = re.compile(r"-32\d{3}")
# Phrases that mark a -32602 as "tool not registered" rather than "bad args".
_TOOL_NOT_FOUND_HINTS = ("not found", "unknown tool", "not registered", "no such tool")


def _extract_jsonrpc_code(text: str) -> str | None:
    """Recover a ``-32NNN`` JSON-RPC code from an isError message body."""
    match = _JSONRPC_CODE_RE.search(text or "")
    return match.group(0) if match else None


def _text_content(result: Any) -> str:
    """Concatenate the ``text`` of every text content block."""
    blocks = getattr(result, "content", None) or []
    parts = [t for b in blocks if (t := getattr(b, "text", None))]
    return "\n".join(parts)


def _map_error_code(raw: Any, message: str = "") -> str:
    """Map a server / JSON-RPC error code to a canonical envelope code.

    ``-32602`` ("Invalid params") is overloaded by the server — it means BOTH
    *tool not registered* AND *bad argument to a registered tool*. Disambiguate
    by the message: an unknown/unregistered-tool message maps to
    :data:`RUNTIME_MCP_TOOL_NOT_FOUND`; otherwise it is a bad argument to a real
    tool → :data:`RUNTIME_MCP_INVALID_PARAMS`. Other server codes pass through
    unchanged so the LLM can still see ``SQL_ERROR``/``-32010``/etc.
    """
    s = str(raw) if raw is not None else ""
    if s == "-32602":
        text = (message or "").lower()
        if any(hint in text for hint in _TOOL_NOT_FOUND_HINTS):
            return RUNTIME_MCP_TOOL_NOT_FOUND
        return RUNTIME_MCP_INVALID_PARAMS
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
    # execute_sql metadata carries 'columns' but no rowCount, so fall back to
    # the length of a list payload — meta.rows should reflect rows returned.
    if "rows" not in meta and isinstance(data, list):
        meta["rows"] = len(data)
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
    """Build a failure Envelope from a structured failure body.

    The server uses two shapes: ``error`` as a ``{code, message, details}``
    object, OR ``error`` as a plain string with the code in a sibling
    ``errorCode`` and detail in ``errorDetails``. Handle both so the real
    diagnostic and code are never lost.
    """
    raw_err = sc.get("error")
    if isinstance(raw_err, dict):
        err: dict[str, Any] = raw_err
    elif isinstance(raw_err, str):
        err = {"message": raw_err}
    else:
        err = {}
    code = err.get("code", sc.get("code", sc.get("errorCode")))
    message = (
        err.get("message")
        or sc.get("message")
        or (raw_err if isinstance(raw_err, str) else None)
        or "MCP tool reported failure"
    )
    raw_details = err.get("details", sc.get("errorDetails"))
    details = raw_details if isinstance(raw_details, dict) else None
    return _error_envelope(
        tool_name,
        _map_error_code(code, str(message)),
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
        raw_code = sc.get("code") if isinstance(sc, dict) else None
        if raw_code is None:
            # No structured code: recover it from the text body (e.g. -32602)
            # so callers never see the internal ENVELOPE_MISSING_OK sentinel.
            raw_code = _extract_jsonrpc_code(message)
        code = (
            _map_error_code(raw_code, message)
            if raw_code is not None
            else RUNTIME_MCP_TOOL_ERROR
        )
        return (
            _error_envelope(
                tool_name,
                code,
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
