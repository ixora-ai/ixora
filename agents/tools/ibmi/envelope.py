"""Envelope types, error codes, and failure-envelope factories.

Every tool returns an :class:`Envelope` — a ``dict[str, Any]`` subclass
whose ``__str__`` emits canonical JSON at the Agno wire boundary. Python
callers either index fields (``env["ok"]``) or read the typed accessors
(``env.ok``, ``env.error_code``); both views read the same underlying dict.
Every failure path produces the same nested shape:
``{ok: False, command, error: {code, message, details?}, ixora}``.
``ixora.source`` is one of the :class:`Source` members.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


def elapsed_ms_since(start: float) -> float:
    """Milliseconds elapsed since a ``time.monotonic()`` mark."""
    return (time.monotonic() - start) * 1000


class Source(StrEnum):
    """Where an Envelope was produced — recorded verbatim in ``ixora.source``.

    The LLM never branches on this; it is an operator-facing provenance tag.
    A :class:`StrEnum` member *is* its string value, so it serializes and
    compares exactly like the legacy bare strings.
    """

    PREFLIGHT = "preflight"  # Python-side validation rejected the call
    MCP = "mcp"  # the MCP server executed the tool (success or domain failure)
    CLI = "cli"  # the bundled ``ibmi`` CLI executed the tool (builder agents)
    MAPEPIRE = "mapepire"  # the in-process Mapepire client executed the tool
    RUNTIME = "runtime"  # the MCP/CLI call never produced a usable result
    PYTHON = "python"  # synthetic success built inside the toolkit


# Python-synthesized error codes. Server-origin codes (SQL_ERROR, AUTH_ERROR,
# etc.) pass through unchanged on the envelope. The LLM can branch on the
# prefix: PREFLIGHT_* = Python-side mistake; RUNTIME_* = the MCP call itself
# failed; ENVELOPE_* = the server replied in a malformed shape. Each constant's
# value equals its name so the wire code reads identically to the symbol.

PREFLIGHT_TOOL_NOT_IN_SCOPE = "PREFLIGHT_TOOL_NOT_IN_SCOPE"
PREFLIGHT_INVALID_JSON = "PREFLIGHT_INVALID_JSON"
PREFLIGHT_READ_ONLY_VIOLATION = "PREFLIGHT_READ_ONLY_VIOLATION"
PREFLIGHT_PATH_OUTSIDE_WORKSPACE = "PREFLIGHT_PATH_OUTSIDE_WORKSPACE"
PREFLIGHT_NO_DISCOVERY_SOURCE = "PREFLIGHT_NO_DISCOVERY_SOURCE"
PREFLIGHT_AMBIGUOUS_DISCOVERY = "PREFLIGHT_AMBIGUOUS_DISCOVERY"
PREFLIGHT_UNKNOWN_TOOLSET = "PREFLIGHT_UNKNOWN_TOOLSET"
PREFLIGHT_FILE_NOT_FOUND = "PREFLIGHT_FILE_NOT_FOUND"
PREFLIGHT_INVALID_YAML = "PREFLIGHT_INVALID_YAML"
PREFLIGHT_SCHEMA_NOT_DISCLOSED = "PREFLIGHT_SCHEMA_NOT_DISCLOSED"
PREFLIGHT_INVALID_INPUT = "PREFLIGHT_INVALID_INPUT"

RUNTIME_MCP_UNREACHABLE = "RUNTIME_MCP_UNREACHABLE"
RUNTIME_MCP_TIMEOUT = "RUNTIME_MCP_TIMEOUT"
RUNTIME_MCP_TOOL_NOT_FOUND = "RUNTIME_MCP_TOOL_NOT_FOUND"
# JSON-RPC -32602 on a tool that IS registered: bad argument (wrong enum,
# too-long string, missing required param) — distinct from tool-not-found.
RUNTIME_MCP_INVALID_PARAMS = "RUNTIME_MCP_INVALID_PARAMS"
# Server reported a tool-level error (``isError``) whose JSON-RPC code was
# not in a structured field — recovered from the text body when possible.
RUNTIME_MCP_TOOL_ERROR = "RUNTIME_MCP_TOOL_ERROR"
# A CL command dispatched via QSYS2.QCMDEXC ran but QCMDEXC reported failure
# (returned -1). The MCP call succeeded; the command itself did not.
RUNTIME_CL_COMMAND_FAILED = "RUNTIME_CL_COMMAND_FAILED"

# The bundled ``ibmi`` CLI backend (builder agents) failed to produce a usable
# result: binary missing, the subprocess timed out, or it exited non-zero with
# no parseable envelope on stdout.
RUNTIME_CLI_NOT_FOUND = "RUNTIME_CLI_NOT_FOUND"
RUNTIME_CLI_TIMEOUT = "RUNTIME_CLI_TIMEOUT"
RUNTIME_EXIT_CODE = "RUNTIME_EXIT_CODE"
# In-process Mapepire backend: the daemon was unreachable / the socket died,
# no response arrived within the deadline, or the daemon refused the
# credentials (HTTP 401/403 on the WebSocket upgrade).
RUNTIME_MAPEPIRE_UNREACHABLE = "RUNTIME_MAPEPIRE_UNREACHABLE"
RUNTIME_MAPEPIRE_TIMEOUT = "RUNTIME_MAPEPIRE_TIMEOUT"
RUNTIME_MAPEPIRE_AUTH_FAILED = "RUNTIME_MAPEPIRE_AUTH_FAILED"

ENVELOPE_PARSE_FAILURE = "ENVELOPE_PARSE_FAILURE"
ENVELOPE_MISSING_OK = "ENVELOPE_MISSING_OK"


class Envelope(dict):
    """Dict subclass that stringifies to canonical JSON.

    Agno calls ``str(result)`` at ``models/base.py``, which invokes this
    ``__str__`` override and emits canonical JSON. Python callers get native
    dict access (``env["ok"]``) plus the typed read-only accessors below
    (``env.ok``, ``env.data``, ``env.error_code``, ``env.elapsed_ms``) so
    branching logic reads attributes instead of poking string keys. The
    accessors are tolerant ``.get`` reads — safe on a partial envelope.
    """

    __slots__ = ()

    def __str__(self) -> str:
        return json.dumps(self, ensure_ascii=False, default=str)

    @property
    def ok(self) -> bool:
        return bool(self.get("ok", False))

    @property
    def data(self) -> Any:
        return self.get("data")

    @property
    def error_code(self) -> str | None:
        error = self.get("error")
        if isinstance(error, Mapping):
            code = error.get("code")
            return str(code) if code is not None else None
        return None

    @property
    def elapsed_ms(self) -> float:
        ixora = self.get("ixora")
        return (
            float(ixora.get("elapsed_ms", 0.0)) if isinstance(ixora, Mapping) else 0.0
        )


def _error_envelope(
    command: str,
    code: str,
    message: str,
    *,
    source: Source,
    elapsed_ms: float = 0.0,
    details: Mapping[str, Any] | None = None,
) -> Envelope:
    """Build a canonical failure envelope tagged with its :class:`Source`."""
    error_obj: dict[str, Any] = {"code": code, "message": message}
    if details:
        error_obj["details"] = dict(details)
    return Envelope(
        {
            "ok": False,
            "command": command,
            "error": error_obj,
            "ixora": _ixora(command, elapsed_ms, source),
        }
    )


def _python_success_envelope(
    command: str,
    data: Any,
    *,
    rows: int,
    elapsed_ms: float,
) -> Envelope:
    """Build a success envelope for Python-only code paths (no MCP call)."""
    return Envelope(
        {
            "ok": True,
            "command": command,
            "data": data,
            "meta": {"rows": rows},
            "ixora": _ixora(command, elapsed_ms, Source.PYTHON),
        }
    )


def _ixora(command: str, elapsed_ms: float, source: Source) -> dict[str, Any]:
    """The shared ``ixora`` provenance block stamped on every envelope."""
    return {"tool": command, "elapsed_ms": round(elapsed_ms, 2), "source": source}


@dataclass(frozen=True)
class PreflightError:
    """Validator return value — converted to an Envelope at the call site."""

    code: str
    message: str
    details: Mapping[str, Any] = field(default_factory=dict)

    def to_envelope(self, command: str, *, elapsed_ms: float = 0.0) -> Envelope:
        return _error_envelope(
            command,
            self.code,
            self.message,
            source=Source.PREFLIGHT,
            elapsed_ms=elapsed_ms,
            details=self.details,
        )
