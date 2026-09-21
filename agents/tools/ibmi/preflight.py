"""Preflight validators — pure functions returning ``PreflightError | None``.

Each ``require_*`` function checks one invariant without touching a
subprocess. The call site converts a non-None return into an
:class:`Envelope` via :meth:`PreflightError.to_envelope`.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .envelope import (
    PREFLIGHT_INVALID_INPUT,
    PREFLIGHT_INVALID_JSON,
    PREFLIGHT_PATH_OUTSIDE_WORKSPACE,
    PREFLIGHT_READ_ONLY_VIOLATION,
    PREFLIGHT_TOOL_NOT_IN_SCOPE,
    PreflightError,
)

_CL_INQUIRY_PREFIXES = ("DSP", "RTV", "PRT", "CHK")

# Object-type vocabularies the server tools accept (QSYS2.GENERATE_SQL and
# SYSTOOLS.RELATED_OBJECTS respectively).
DESCRIBE_OBJECT_TYPES = frozenset(
    {
        "ALIAS",
        "CONSTRAINT",
        "FUNCTION",
        "INDEX",
        "MASK",
        "PERMISSION",
        "PROCEDURE",
        "SCHEMA",
        "SEQUENCE",
        "TABLE",
        "TRIGGER",
        "TYPE",
        "VARIABLE",
        "VIEW",
        "XSR",
    }
)
RELATED_OBJECT_TYPES = frozenset(
    {
        "ALIAS",
        "FOREIGN KEY",
        "FUNCTION",
        "HISTORY TABLE",
        "INDEX",
        "KEYED LOGICAL FILE",
        "LOGICAL FILE",
        "MASK",
        "MATERIALIZED QUERY TABLE",
        "PERMISSION",
        "PROCEDURE",
        "TEXT INDEX",
        "TRIGGER",
        "VARIABLE",
        "VIEW",
        "XML SCHEMA",
    }
)


def require_object_type(
    value: Any, allowed: frozenset[str], field: str
) -> PreflightError | None:
    """Reject an object type outside ``allowed`` (case-insensitive)."""
    if not isinstance(value, str) or value.strip().upper() not in allowed:
        return PreflightError(
            code=PREFLIGHT_INVALID_INPUT,
            message=f"{field} must be one of {sorted(allowed)}; got {value!r}.",
            details={"field": field, "allowed": sorted(allowed)},
        )
    return None


# Statement-level read-only gate. Mirrors the MCP server's execute_sql
# guard (max length 10 000; only a query may run under read-only). The JDBC
# ``access=read call`` job property is the real floor; this gate just fails
# fast, before a round trip, with a code the model can act on.
MAX_SQL_LENGTH = 10_000
_READ_ONLY_FIRST_TOKENS = frozenset({"SELECT", "WITH", "VALUES"})


def _strip_sql_prologue(statement: str) -> str:
    """Drop leading whitespace, ``--`` / ``/* */`` comments, and opening parens."""
    s = statement.lstrip()
    while s:
        if s.startswith("--"):
            _, _, s = s.partition("\n")
        elif s.startswith("/*"):
            _, sep, s = s.partition("*/")
            if not sep:
                return ""
        elif s.startswith("("):
            s = s[1:]
        else:
            break
        s = s.lstrip()
    return s


def require_read_only_sql(statement: str) -> PreflightError | None:
    """Reject anything that is not a single query when the job is read-only.

    Allowed first token: ``SELECT``, ``WITH``, ``VALUES``. Multi-statement
    input (a ``;`` followed by more text) and statements over
    :data:`MAX_SQL_LENGTH` are rejected too. Purely lexical on purpose: Db2
    itself enforces ``access=read call`` on the job, so this is a fast,
    explainable fail rather than the security boundary.
    """
    if len(statement) > MAX_SQL_LENGTH:
        return PreflightError(
            code=PREFLIGHT_INVALID_INPUT,
            message=f"statement exceeds {MAX_SQL_LENGTH} characters.",
            details={"length": len(statement), "max": MAX_SQL_LENGTH},
        )
    body = _strip_sql_prologue(statement)
    match = re.match(r"[A-Za-z_]+", body)
    first = match.group(0).upper() if match else ""
    if first not in _READ_ONLY_FIRST_TOKENS:
        return PreflightError(
            code=PREFLIGHT_READ_ONLY_VIOLATION,
            message=(
                "Read-only mode: only SELECT / WITH / VALUES statements may run "
                f"(got {first or 'an empty statement'!r}). Data changes are not "
                "permitted through this tool."
            ),
            details={"first_token": first},
        )
    head, sep, tail = body.rstrip().rstrip(";").partition(";")
    if sep and tail.strip() and not _semicolon_inside_literal(head):
        return PreflightError(
            code=PREFLIGHT_READ_ONLY_VIOLATION,
            message="Read-only mode: one statement per call (found a second ';').",
        )
    return None


def _semicolon_inside_literal(head: str) -> bool:
    """True when the first ``;`` sits inside an unterminated ``'...'`` literal."""
    return head.count("'") % 2 == 1


def require_nonempty(value: Any, field: str) -> PreflightError | None:
    """Reject empty / whitespace-only string args.

    For free-form text such as SQL statements: newlines and tabs are valid
    whitespace *inside* a statement (multi-line/formatted SQL is the norm), so
    only emptiness is rejected here. Use :func:`require_identifier` for
    single-token names (schema / table / object) where control characters
    should never appear.
    """
    if not isinstance(value, str) or not value.strip():
        return PreflightError(
            code=PREFLIGHT_INVALID_INPUT,
            message=f"{field} must be a non-empty, non-whitespace string.",
            details={"field": field},
        )
    return None


def require_identifier(value: Any, field: str) -> PreflightError | None:
    """Reject empty/whitespace-only OR control-char-laden identifiers.

    Stricter than :func:`require_nonempty`: a schema/table/object name is a
    single token, so any control character — C0 (incl. tab/newline), DEL
    (0x7F), or the C1 range (0x80-0x9F) — is rejected; they appear only by
    mistake or injection. (Printable Unicode, e.g. CJK, is allowed.)
    """
    err = require_nonempty(value, field)
    if err is not None:
        return err
    if any(ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F for ch in value):
        return PreflightError(
            code=PREFLIGHT_INVALID_INPUT,
            message=f"{field} contains control characters.",
            details={"field": field},
        )
    return None


def _is_inquiry_cl(command: str) -> bool:
    token = command.strip().upper().split(None, 1)[0] if command.strip() else ""
    return any(token.startswith(pref) for pref in _CL_INQUIRY_PREFIXES)


def require_toolset_scope(
    tool_name: str,
    toolsets: tuple[str, ...],
    allowed: frozenset[str],
    scoped: bool = False,
) -> PreflightError | None:
    # ``scoped=True`` means the agent declared an explicit scope (curated
    # toolsets or builder dependencies). Then an EMPTY ``allowed`` denies
    # every tool — the scope must fail closed, never silently fall open.
    if scoped:
        if tool_name in allowed:
            return None
        return PreflightError(
            code=PREFLIGHT_TOOL_NOT_IN_SCOPE,
            message=(
                f"Tool '{tool_name}' is not in the configured scope "
                f"(toolsets={list(toolsets)}). Call list_tools() to "
                f"see the allowed set."
            ),
            details={"toolsets": list(toolsets), "allowed_tools": sorted(allowed)},
        )
    # Unrestricted legacy default: an agent with no declared scope
    # (static ``ixora_tools()`` — no toolsets, no deps) allows every tool.
    if not toolsets and not allowed:
        return None
    if tool_name in allowed:
        return None
    return PreflightError(
        code=PREFLIGHT_TOOL_NOT_IN_SCOPE,
        message=(
            f"Tool '{tool_name}' is not in the configured scope "
            f"(toolsets={list(toolsets)}). Call list_tools() to "
            f"see the allowed set."
        ),
        details={
            "toolsets": list(toolsets),
            "allowed_tools": sorted(allowed),
        },
    )


def require_inquiry_verb(command: str) -> PreflightError | None:
    if _is_inquiry_cl(command):
        return None
    return PreflightError(
        code=PREFLIGHT_READ_ONLY_VIOLATION,
        message=(
            "Read-only mode: CL command does not match inquiry verb "
            "allowlist. Set read_only=False to override."
        ),
        details={"command": command},
    )


def require_workspace_path(path: Path, cwd: Path) -> PreflightError | None:
    try:
        path.relative_to(cwd)
    except ValueError:
        return PreflightError(
            code=PREFLIGHT_PATH_OUTSIDE_WORKSPACE,
            message=f"Path outside workspace: {path}",
        )
    return None


def parse_tool_parameters(
    parameters: str,
) -> tuple[dict[str, Any] | None, PreflightError | None]:
    """Parse ``run_tool`` parameters JSON. Returns ``(params, error)``."""
    if not parameters:
        return {}, None
    try:
        parsed = json.loads(parameters)
    except json.JSONDecodeError:
        return None, PreflightError(
            code=PREFLIGHT_INVALID_JSON,
            message=f"Invalid parameters JSON: {parameters}",
        )
    if not isinstance(parsed, dict):
        return None, PreflightError(
            code=PREFLIGHT_INVALID_JSON,
            message="Parameters must be a JSON object (mapping).",
        )
    return parsed, None


def coerce_tool_parameters(
    parameters: object,
) -> tuple[dict[str, Any] | None, PreflightError | None]:
    """Normalize ``run_tool``'s ``parameters`` arg to a dict. Returns ``(params, error)``.

    Typed ``object`` because the value arrives from the LLM as deserialized
    JSON and is not type-enforced. Accepts a native dict (preferred), a
    JSON-object string (legacy), or ``None`` / ``""`` (no params). Any other
    type — a JSON number/array/bool, a set — is rejected uniformly:
    ``json.loads`` would crash on it and falsy values (``0`` / ``[]`` /
    ``False``) would otherwise be coerced to ``{}``.
    """
    if parameters is None or parameters == "":
        return {}, None
    if isinstance(parameters, dict):
        return parameters, None
    if not isinstance(parameters, str):
        return None, PreflightError(
            code=PREFLIGHT_INVALID_INPUT,
            message=(
                "parameters must be a JSON object (dict) or a JSON-object "
                f"string; got {type(parameters).__name__}."
            ),
        )
    return parse_tool_parameters(parameters)


def split_object_name(
    object_name: str,
) -> tuple[str | None, str] | PreflightError:
    """Split ``SCHEMA.OBJECT`` into ``(library, object)``.

    An unqualified name returns ``(None, object_name)``. More than one ``.``,
    or an empty half, is a :class:`PreflightError` the caller surfaces as an
    envelope.
    """
    if "." not in object_name:
        return None, object_name
    if object_name.count(".") > 1:
        return PreflightError(
            code=PREFLIGHT_INVALID_INPUT,
            message="object_name must be SCHEMA.OBJECT (at most one '.').",
        )
    library, _, name = object_name.partition(".")
    if not library.strip() or not name.strip():
        return PreflightError(
            code=PREFLIGHT_INVALID_INPUT,
            message="object_name halves (SCHEMA.OBJECT) must be non-empty.",
        )
    return library, name
