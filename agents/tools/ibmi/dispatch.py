"""MCP result parser.

:func:`_parse_mcp_result` turns an MCP ``CallToolResult`` (the object
returned by ``ClientSession.call_tool``) into a canonical
:class:`Envelope`. The per-tool ``structuredContent`` payload is modeled
once in :mod:`.responses` (:class:`MCPToolPayload`); this module is only
the thin flow that maps a validated payload onto an Envelope.

The ``ibmi-mcp-server`` reports failures three ways and the parser must
handle all of them:

1. JSON-RPC ``error`` — surfaces as an exception from ``call_tool`` and
   is handled by the caller (:meth:`IBMiToolkit._dispatch`), not here.
2. ``result.isError is True`` — a tool-level/unhandled error; the body
   carries an ``error`` object or a top-level ``{code, message}``, else
   only a text block with the JSON-RPC code.
3. ``structuredContent.success is False`` — a domain failure on an
   otherwise-OK call (e.g. ``execute_sql`` on a missing table).
   ``isError`` is *absent* in this case — never key off ``isError is
   False`` to decide success.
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
from .responses import MCPToolPayload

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


def _success_envelope(
    tool_name: str, payload: MCPToolPayload, *, elapsed_ms: float
) -> Envelope:
    """Build a success Envelope from a validated payload.

    ``meta`` is the server's ``metadata`` block verbatim, with ``rows``
    layered on top (the count reconciled across its two placements).
    """
    meta = payload.meta
    rows = payload.rows
    if rows is not None:
        meta["rows"] = rows
    return Envelope(
        {
            "ok": True,
            "command": tool_name,
            "data": payload.body,
            "meta": meta,
            "ixora": {
                "tool": tool_name,
                "elapsed_ms": round(elapsed_ms, 2),
                "source": "mcp",
            },
        }
    )


def _failure_envelope(
    tool_name: str, payload: MCPToolPayload, *, elapsed_ms: float
) -> Envelope:
    """Build a failure Envelope from a validated payload's error fields."""
    code, message, details = payload.error_fields()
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
    sc = getattr(result, "structuredContent", None)
    payload = MCPToolPayload.model_validate(sc) if isinstance(sc, dict) else None

    # Channel 1: protocol/tool-level error (isError). Use the structured error
    # body if present, else recover the JSON-RPC code from the text block.
    if getattr(result, "isError", False):
        if payload is not None and (
            payload.error is not None or payload.code is not None
        ):
            return _failure_envelope(tool_name, payload, elapsed_ms=elapsed_ms), None
        message = _text_content(result) or "MCP tool returned an error"
        raw_code = _extract_jsonrpc_code(message)
        code = (
            _map_error_code(raw_code, message)
            if raw_code is not None
            else RUNTIME_MCP_TOOL_ERROR
        )
        return (
            _error_envelope(
                tool_name, code, message, source="mcp", elapsed_ms=elapsed_ms
            ),
            None,
        )

    # Channel 2: domain failure on an otherwise-OK call (success:false, no isError).
    if payload is not None and payload.is_failure:
        return _failure_envelope(tool_name, payload, elapsed_ms=elapsed_ms), None

    # Success — structured body.
    if payload is not None:
        return _success_envelope(tool_name, payload, elapsed_ms=elapsed_ms), None

    # Channel 3: no structuredContent — fall back to the text content block.
    text = _text_content(result).strip()
    if not text:
        return (
            _success_envelope(
                tool_name, MCPToolPayload(data=None), elapsed_ms=elapsed_ms
            ),
            None,
        )
    try:
        decoded = json.loads(text)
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
    payload = (
        MCPToolPayload.model_validate(decoded)
        if isinstance(decoded, dict)
        else MCPToolPayload(data=decoded)
    )
    if payload.is_failure:
        return _failure_envelope(tool_name, payload, elapsed_ms=elapsed_ms), None
    return _success_envelope(tool_name, payload, elapsed_ms=elapsed_ms), None
