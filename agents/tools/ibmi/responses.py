"""Pydantic models for the MCP server's ``structuredContent`` payloads.

The MCP *protocol* envelope (``CallToolResult``: ``content`` /
``structuredContent`` / ``isError``) is already a pydantic model in the ``mcp``
SDK and is read as-is via ``getattr``. This module models the *inner* per-tool
payload carried in ``structuredContent`` — the part that varies by
``ibmi-mcp-server`` version. **When the server changes a payload field, edit the
model here**; the parser and tests read through these typed fields instead of
poking at raw dict keys.

The v0.5.1 server emits two payload families:

- **Built-in tools** (``execute_sql``, ``list_schemas``, ``list_tables_in_schema``,
  ``get_table_columns``, ``validate_query``): ``rowCount`` / ``executionTime`` are
  TOP-LEVEL siblings of ``data``; only ``execute_sql`` carries
  ``metadata:{columns}`` and only ``validate_query`` carries ``objectValidation``.
  ``describe_sql_object`` is the odd one out — no ``data`` array, a ``sql`` string
  plus echoed ``object_name`` / ``object_library`` / ``object_type``.
- **YAML / ``run_tool`` path**: ``{success, data, metadata:{rowCount,
  executionTime, columns, …}}`` with the count NESTED under ``metadata``, and on
  failure a *different* shape ``{success: false, data: [], error: <string>,
  errorCode, errorDetails}``.

:class:`MCPToolPayload` covers both families: a field only one family emits is
simply ``None`` on the other. The count living in two places is reconciled once
in :attr:`~MCPToolPayload.rows`; the two error vocabularies collapse once in
:meth:`~MCPToolPayload.error_fields`. ``extra="allow"`` lets a brand-new server
field ride along untouched (it flows through ``model_dump``), so additive server
changes never break parsing.
"""

from __future__ import annotations

import logging
from typing import Any

from pydantic import BaseModel, ConfigDict, model_validator

logger = logging.getLogger(__name__)


class _Permissive(BaseModel):
    # extra="allow": a NEW server field rides along in __pydantic_extra__ and is
    # never lost (it flows through model_dump). We mirror only the fields the
    # Envelope needs; a RENAMED field we depend on reads None on its typed slot —
    # a one-line fix here, not a silent dict-key miss buried in a branch.
    model_config = ConfigDict(extra="allow")


class MCPMetadata(_Permissive):
    """The ``metadata`` block. The YAML family nests the count here; ``execute_sql``
    carries only ``columns``."""

    rowCount: int | None = None
    executionTime: float | None = None
    columns: list[dict[str, Any]] | None = None


class MCPErrorObject(_Permissive):
    """Built-in family error: ``error: {code, message, details}``."""

    code: str | int | None = None
    message: str | None = None
    details: dict[str, Any] | None = None


class MCPToolPayload(_Permissive):
    """The inner server envelope carried in ``structuredContent`` (both families)."""

    success: bool | None = None

    # Row payload. describe_sql_object omits `data` and echoes a `sql` string plus
    # object_name/library/type (which land in __pydantic_extra__).
    data: Any = None

    # Count — built-ins put it TOP-LEVEL; the YAML path nests it under `metadata`.
    # Both accepted; reconciled in `.rows`.
    rowCount: int | None = None
    metadata: MCPMetadata | None = None

    # Error — built-ins: an OBJECT {code, message, details}. YAML path: a STRING in
    # `error` with code/detail in sibling errorCode/errorDetails. Some isError
    # bodies instead carry {code, message} at the TOP level (no `error` key).
    error: MCPErrorObject | str | None = None
    code: str | int | None = None
    message: str | None = None
    errorCode: str | int | None = None
    errorDetails: Any = None

    # ---- derived accessors: each heuristic lives in exactly ONE place ----

    @property
    def is_failure(self) -> bool:
        """Domain-failure signal — ``success is False`` ONLY. An empty ``data``
        with ``success: true`` (validate_query's syntax-error signal) is NOT a
        failure."""
        return self.success is False

    @property
    def body(self) -> Any:
        """The Envelope ``data`` value.

        For row-returning tools, the ``data`` array verbatim. For
        ``describe_sql_object`` (no ``data`` key) the legacy shape: every server
        field except ``success`` / ``metadata``, so the ``sql`` DDL *and* the
        echoed ``object_name`` / ``object_library`` / ``object_type`` all reach
        the LLM.
        """
        if "data" in self.model_fields_set:
            return self.data
        dumped = self.model_dump(exclude_unset=True)
        dumped.pop("success", None)
        dumped.pop("metadata", None)
        return dumped

    @property
    def rows(self) -> int | None:
        """Row count, reconciled across the two placements. ``len(data)`` is the
        last resort — ``execute_sql`` exposes the count top-level (equal to
        ``len(data)``), the YAML path nests it under ``metadata``."""
        if self.rowCount is not None:
            return self.rowCount
        if self.metadata is not None and self.metadata.rowCount is not None:
            return self.metadata.rowCount
        if isinstance(self.data, list):
            return len(self.data)
        return None

    @property
    def meta(self) -> dict[str, Any]:
        """The ``metadata`` block flattened into the Envelope ``meta`` verbatim
        (count / columns / timing preserved for the LLM). The parser adds ``rows``
        on top — matching the legacy ``dict(metadata)`` + ``rows`` shape."""
        if self.metadata is None:
            return {}
        return self.metadata.model_dump(exclude_unset=True)

    def error_fields(self) -> tuple[str | int | None, str, dict[str, Any] | None]:
        """``(code, message, details)`` — collapses the two error vocabularies.

        Precedence mirrors the legacy parser: the error-object field first, then
        the top-level sibling, then the bare error string / a generic default.
        """
        obj = self.error if isinstance(self.error, MCPErrorObject) else None
        raw_str = self.error if isinstance(self.error, str) else None

        code = _first_not_none(obj.code if obj else None, self.code, self.errorCode)
        message = (
            (obj.message if obj else None)
            or self.message
            or raw_str
            or "MCP tool reported failure"
        )
        details = obj.details if obj and isinstance(obj.details, dict) else None
        if details is None and isinstance(self.errorDetails, dict):
            details = self.errorDetails
        return code, message, details

    @model_validator(mode="after")
    def _warn_on_unmapped_count(self) -> MCPToolPayload:
        # Rename detector. If no recognized rowCount is present but the payload
        # carries a count-like field under an unmodeled name, the server probably
        # renamed rowCount — surface it once rather than silently falling back to
        # len(data). Fires only on the rename signature (a count-like extra is
        # present), so today's tools (rowCount present, or describe with no count)
        # stay quiet.
        if self.success is False:
            return self
        if self.rowCount is not None or (
            self.metadata is not None and self.metadata.rowCount is not None
        ):
            return self
        suspects = _count_like_extras(self.__pydantic_extra__)
        if self.metadata is not None:
            suspects += _count_like_extras(self.metadata.__pydantic_extra__)
        if suspects:
            logger.warning(
                "MCP payload has no recognized rowCount but carries count-like "
                "field(s) %s; the server may have renamed rowCount — update "
                "MCPToolPayload/MCPMetadata in agents/tools/ibmi/responses.py.",
                suspects,
            )
        return self


def _first_not_none(*values: Any) -> Any:
    for value in values:
        if value is not None:
            return value
    return None


def _count_like_extras(extra: dict[str, Any] | None) -> list[str]:
    if not extra:
        return []
    return [key for key in extra if "count" in key.lower()]
