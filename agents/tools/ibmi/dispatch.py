"""MCP result parsing and error mapping.

The two boundaries between a raw MCP call and an :class:`Envelope` live here:

- :func:`parse_mcp_result` turns a successful (or domain-failed)
  ``CallToolResult`` into an Envelope. The per-tool ``structuredContent``
  payload is modeled once in :mod:`.responses` (:class:`MCPToolPayload`); this
  module is the thin flow mapping a validated payload onto an Envelope.
- :func:`error_envelope_from_exception` turns an exception raised *by*
  ``call_tool`` (a JSON-RPC error, an unreachable server) into an Envelope.

Both disambiguate the overloaded ``-32602`` code — "tool not registered" vs.
"bad argument to a registered tool" — by the same rule, :func:`_is_tool_not_found`.

The ``ibmi-mcp-server`` reports failure three ways and the parser handles all:

1. JSON-RPC ``error`` — raised as an exception from ``call_tool``; handled by
   :func:`error_envelope_from_exception`, not :func:`parse_mcp_result`.
2. ``result.isError is True`` — a tool-level/unhandled error; the body carries
   an ``error`` object or a top-level ``{code, message}``, else only a text
   block with the JSON-RPC code.
3. ``structuredContent.success is False`` — a domain failure on an otherwise-OK
   call (e.g. ``execute_sql`` on a missing table). ``isError`` is *absent*
   here — never key off ``isError is False`` to decide success.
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
    RUNTIME_MCP_UNREACHABLE,
    Envelope,
    Source,
    _error_envelope,
)
from .responses import MCPToolPayload

# JSON-RPC / server error codes embedded in an isError text body, e.g.
# "MCP error -32602: Input validation error". The structuredContent is null
# for these, so the code lives only in the message text.
_JSONRPC_CODE_RE = re.compile(r"-32\d{3}")
# Phrases that mark a -32602 as "tool not registered" rather than "bad args".
_TOOL_NOT_FOUND_HINTS = ("not found", "unknown tool", "not registered", "no such tool")


def parse_mcp_result(result: Any, tool_name: str, elapsed_ms: float) -> Envelope:
    """Parse a successful/domain-failed ``CallToolResult`` into an Envelope.

    A call failed when ANY of: ``isError is True``, or
    ``structuredContent.success is False``. Missing ``isError`` means *not an
    error* (it defaults to ``False``).
    """
    structured = getattr(result, "structuredContent", None)
    payload = (
        MCPToolPayload.model_validate(structured)
        if isinstance(structured, dict)
        else None
    )

    # Channel 1: protocol/tool-level error (isError). Prefer the structured
    # error body; else recover the JSON-RPC code from the text block.
    if getattr(result, "isError", False):
        if payload is not None and (
            payload.error is not None or payload.code is not None
        ):
            return _failure(tool_name, payload, elapsed_ms)
        message = _text_content(result) or "MCP tool returned an error"
        raw_code = _extract_jsonrpc_code(message)
        code = (
            _map_error_code(raw_code, message) if raw_code else RUNTIME_MCP_TOOL_ERROR
        )
        return _error_envelope(
            tool_name, code, message, source=Source.MCP, elapsed_ms=elapsed_ms
        )

    # Channel 2: domain failure on an otherwise-OK call (success:false, no isError).
    if payload is not None:
        if payload.is_failure:
            return _failure(tool_name, payload, elapsed_ms)
        return _success(tool_name, payload, elapsed_ms)

    # Channel 3: no structuredContent — fall back to the text content block.
    return _parse_text_fallback(result, tool_name, elapsed_ms)


def error_envelope_from_exception(
    exc: Exception, *, command: str, server_tool: str, elapsed_ms: float
) -> Envelope:
    """Map an exception raised by ``call_tool`` onto a ``RUNTIME_*`` Envelope.

    ``-32602`` ("invalid params") is overloaded: tool-not-registered OR a bad
    argument to a registered tool. Disambiguated by the message so the LLM is
    not told to check registration when the argument was wrong.
    """
    raw_code = getattr(getattr(exc, "error", None), "code", None)
    text = str(exc)
    if raw_code == -32602 or "-32602" in text:
        if _is_tool_not_found(text):
            code = RUNTIME_MCP_TOOL_NOT_FOUND
            message = f"Tool '{server_tool}' is not registered on this MCP server"
        else:
            code = RUNTIME_MCP_INVALID_PARAMS
            message = f"Invalid arguments for tool '{server_tool}': {exc}"
    else:
        code = RUNTIME_MCP_UNREACHABLE
        message = f"MCP call to '{server_tool}' failed: {exc}"
    return _error_envelope(
        command, code, message, source=Source.RUNTIME, elapsed_ms=elapsed_ms
    )


# --- internals -----------------------------------------------------------


def _success(tool_name: str, payload: MCPToolPayload, elapsed_ms: float) -> Envelope:
    """Build a success Envelope — the server's ``metadata`` block verbatim with
    ``rows`` (reconciled across its two placements) layered on top."""
    meta = payload.meta
    if payload.rows is not None:
        meta["rows"] = payload.rows
    return Envelope(
        {
            "ok": True,
            "command": tool_name,
            "data": payload.body,
            "meta": meta,
            "ixora": {
                "tool": tool_name,
                "elapsed_ms": round(elapsed_ms, 2),
                "source": Source.MCP,
            },
        }
    )


def _failure(tool_name: str, payload: MCPToolPayload, elapsed_ms: float) -> Envelope:
    """Build a failure Envelope from a validated payload's collapsed error fields."""
    code, message, details = payload.error_fields()
    return _error_envelope(
        tool_name,
        _map_error_code(code, str(message)),
        str(message),
        source=Source.MCP,
        elapsed_ms=elapsed_ms,
        details=details,
    )


def _parse_text_fallback(result: Any, tool_name: str, elapsed_ms: float) -> Envelope:
    """No ``structuredContent`` — decode the text content block as JSON."""
    text = _text_content(result).strip()
    if not text:
        return _success(tool_name, MCPToolPayload(data=None), elapsed_ms)
    try:
        decoded = json.loads(text)
    except (ValueError, TypeError):
        return _error_envelope(
            tool_name,
            ENVELOPE_PARSE_FAILURE,
            "MCP tool output was not valid JSON",
            source=Source.RUNTIME,
            elapsed_ms=elapsed_ms,
            details={"text": text[:500]},
        )
    payload = (
        MCPToolPayload.model_validate(decoded)
        if isinstance(decoded, dict)
        else MCPToolPayload(data=decoded)
    )
    if payload.is_failure:
        return _failure(tool_name, payload, elapsed_ms)
    return _success(tool_name, payload, elapsed_ms)


def _map_error_code(raw: Any, message: str = "") -> str:
    """Map a server / JSON-RPC error code to a canonical envelope code.

    ``-32602`` ("Invalid params") is overloaded by the server — it means BOTH
    *tool not registered* AND *bad argument to a registered tool*. Other server
    codes pass through unchanged so the LLM still sees ``SQL_ERROR``/``-32010``.
    """
    code = str(raw) if raw is not None else ""
    if code == "-32602":
        return (
            RUNTIME_MCP_TOOL_NOT_FOUND
            if _is_tool_not_found(message)
            else RUNTIME_MCP_INVALID_PARAMS
        )
    return code or ENVELOPE_MISSING_OK


def _is_tool_not_found(message: str) -> bool:
    lowered = (message or "").lower()
    return any(hint in lowered for hint in _TOOL_NOT_FOUND_HINTS)


def _extract_jsonrpc_code(text: str) -> str | None:
    """Recover a ``-32NNN`` JSON-RPC code from an isError message body."""
    match = _JSONRPC_CODE_RE.search(text or "")
    return match.group(0) if match else None


def _text_content(result: Any) -> str:
    """Concatenate the ``text`` of every text content block."""
    blocks = getattr(result, "content", None) or []
    return "\n".join(t for b in blocks if (t := getattr(b, "text", None)))
