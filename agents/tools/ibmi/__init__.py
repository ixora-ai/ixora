"""IBM i toolkit — runs IBM i tools through the ibmi-mcp-server.

SECURITY: SQL literals are escaped by doubling single quotes (Db2 rule);
f-string SQL is prohibited. ``list_tools`` refuses paths outside the
workspace.

Every tool returns an :class:`Envelope` — a ``dict[str, Any]`` subclass
that stringifies to canonical JSON at the Agno wire boundary. Every
failure path produces the same nested shape:
``{ok: False, command, error: {code, message, details?}, ixora}``.
``ixora.source`` is one of ``"preflight"``, ``"mcp"``, ``"runtime"``, or ``"python"``.

Package layout (one concern per submodule):

- :mod:`.envelope` — Envelope, Source, PreflightError, error codes, factories
- :mod:`.sql` — pure SQL builders
- :mod:`.preflight` — pure validators / coercers returning ``PreflightError``
- :mod:`.responses` — Pydantic models for the server's ``structuredContent``
- :mod:`.dispatch` — ``CallToolResult`` / exception → Envelope mapping
- :mod:`.scope` — per-call tool-scope resolution (:class:`~.scope.Scope`)
- :mod:`.discovery` — local list/describe from ``toolsets.json`` (no MCP)
- :mod:`.toolkit` — :class:`IBMiToolkit`, the MCP-backed toolkit class
"""

from __future__ import annotations

# --- Envelope types + error codes (§B) -------------------------------
from .envelope import (
    ENVELOPE_MISSING_OK,
    ENVELOPE_PARSE_FAILURE,
    PREFLIGHT_AMBIGUOUS_DISCOVERY,
    PREFLIGHT_FILE_NOT_FOUND,
    PREFLIGHT_INVALID_INPUT,
    PREFLIGHT_INVALID_JSON,
    PREFLIGHT_INVALID_YAML,
    PREFLIGHT_NO_DISCOVERY_SOURCE,
    PREFLIGHT_PATH_OUTSIDE_WORKSPACE,
    PREFLIGHT_READ_ONLY_VIOLATION,
    PREFLIGHT_SCHEMA_NOT_DISCLOSED,
    PREFLIGHT_TOOL_NOT_IN_SCOPE,
    PREFLIGHT_UNKNOWN_TOOLSET,
    RUNTIME_CL_COMMAND_FAILED,
    RUNTIME_CLI_NOT_FOUND,
    RUNTIME_CLI_TIMEOUT,
    RUNTIME_EXIT_CODE,
    RUNTIME_MCP_INVALID_PARAMS,
    RUNTIME_MCP_TIMEOUT,
    RUNTIME_MCP_TOOL_ERROR,
    RUNTIME_MCP_TOOL_NOT_FOUND,
    RUNTIME_MCP_UNREACHABLE,
    Envelope,
    PreflightError,
)

# --- SQL builders (§C) ------------------------------------------------
from .sql import (
    _escape_sql_literal,
    qcmdexc_wrap,
    services_info_query,
)

# --- Toolkit class (§F + §G) -----------------------------------------
from .toolkit import IBMiToolkit

__all__ = [
    # Toolkit — the primary export, used by all production consumers
    "IBMiToolkit",
    # Envelope types
    "Envelope",
    "PreflightError",
    # SQL builders — pure functions, imported by tests
    "_escape_sql_literal",
    "qcmdexc_wrap",
    "services_info_query",
    # Error codes — imported by tests + referenced internally
    "ENVELOPE_MISSING_OK",
    "ENVELOPE_PARSE_FAILURE",
    "PREFLIGHT_AMBIGUOUS_DISCOVERY",
    "PREFLIGHT_FILE_NOT_FOUND",
    "PREFLIGHT_INVALID_INPUT",
    "PREFLIGHT_INVALID_JSON",
    "PREFLIGHT_INVALID_YAML",
    "PREFLIGHT_NO_DISCOVERY_SOURCE",
    "PREFLIGHT_PATH_OUTSIDE_WORKSPACE",
    "PREFLIGHT_READ_ONLY_VIOLATION",
    "PREFLIGHT_SCHEMA_NOT_DISCLOSED",
    "PREFLIGHT_TOOL_NOT_IN_SCOPE",
    "PREFLIGHT_UNKNOWN_TOOLSET",
    "RUNTIME_CL_COMMAND_FAILED",
    "RUNTIME_CLI_NOT_FOUND",
    "RUNTIME_CLI_TIMEOUT",
    "RUNTIME_EXIT_CODE",
    "RUNTIME_MCP_INVALID_PARAMS",
    "RUNTIME_MCP_TIMEOUT",
    "RUNTIME_MCP_TOOL_ERROR",
    "RUNTIME_MCP_TOOL_NOT_FOUND",
    "RUNTIME_MCP_UNREACHABLE",
]
