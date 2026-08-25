"""Sanitize tool input schemas when Anthropic structured output is active.

When Agno sends ``output_config.format`` (i.e. the agent has ``response_format`` /
``output_schema``), Anthropic enforces a stricter JSON Schema subset across
every tool ``input_schema`` in the request — not just the output schema.
Common Pydantic-derived MCP tool schemas trip this with two errors:

  - ``"For 'integer' type, properties maximum, minimum are not supported"``
  - ``"For 'object' type, 'additionalProperties: object' is not supported.
     Please set 'additionalProperties' to false"``

The underlying schemas are valid JSON Schema (Draft-07) and work fine on
non-structured runs. Agno's ``format_tools_for_model`` already forces
``additionalProperties: false`` recursively, but does not strip the numeric
or string constraints that Anthropic's strict subset rejects.

This patch wraps ``Claude._prepare_request_kwargs``. When the prepared
request includes ``output_config.format`` AND ``tools``, every tool's
``input_schema`` is walked and unsupported keywords are dropped in place.
Non-structured runs are untouched (no ``output_config.format`` → early return).

Remove once Agno handles this in ``format_tools_for_model``.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

# Keywords Anthropic rejects on tool input_schemas when output_config.format is set.
# Sourced from observed API errors against claude-sonnet-4-6.
_UNSUPPORTED_KEYWORDS: frozenset[str] = frozenset(
    {
        # numeric constraints
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        # string constraints
        "minLength",
        "maxLength",
        "pattern",
        "format",
        # array constraints
        "minItems",
        "maxItems",
        "uniqueItems",
        "contains",
        "minContains",
        "maxContains",
        # object constraints
        "propertyNames",
        "minProperties",
        "maxProperties",
        "unevaluatedProperties",
        "unevaluatedItems",
        "dependentRequired",
        "dependentSchemas",
        # metadata that Anthropic ignores or rejects
        "readOnly",
        "writeOnly",
    }
)

# Keys whose values are themselves schemas (or lists/dicts of schemas) and
# must be recursed into.
_SCHEMA_CONTAINER_KEYS: frozenset[str] = frozenset(
    {"properties", "$defs", "definitions", "patternProperties"}
)
_SCHEMA_LIST_KEYS: frozenset[str] = frozenset(
    {"allOf", "anyOf", "oneOf", "prefixItems"}
)
_SCHEMA_VALUE_KEYS: frozenset[str] = frozenset({"items", "not", "if", "then", "else"})


def _sanitize_schema(schema: Any) -> None:
    """Recursively strip unsupported keywords from a JSON Schema in place."""
    if not isinstance(schema, dict):
        return

    for kw in _UNSUPPORTED_KEYWORDS:
        schema.pop(kw, None)

    # additionalProperties must be a literal bool in Anthropic strict mode.
    if "additionalProperties" in schema and not isinstance(
        schema["additionalProperties"], bool
    ):
        schema["additionalProperties"] = False

    for key in _SCHEMA_CONTAINER_KEYS:
        container = schema.get(key)
        if isinstance(container, dict):
            for sub in container.values():
                _sanitize_schema(sub)

    for key in _SCHEMA_LIST_KEYS:
        items = schema.get(key)
        if isinstance(items, list):
            for sub in items:
                _sanitize_schema(sub)

    for key in _SCHEMA_VALUE_KEYS:
        if key in schema:
            _sanitize_schema(schema[key])


def _install() -> None:
    """Wrap Claude._prepare_request_kwargs once.

    Idempotent: re-imports of this module no-op via the sentinel attribute.
    """
    from agno.models.anthropic.claude import Claude

    sentinel = "_ixora_strict_tools_patched"
    if getattr(Claude, sentinel, False):
        return

    original = Claude._prepare_request_kwargs

    def _patched(self: Claude, *args: Any, **kwargs: Any) -> dict[str, Any]:
        request_kwargs = original(self, *args, **kwargs)
        if not (request_kwargs.get("output_config") or {}).get("format"):
            return request_kwargs
        tools = request_kwargs.get("tools")
        if not tools:
            return request_kwargs
        for tool in tools:
            if isinstance(tool, dict):
                input_schema = tool.get("input_schema")
                if isinstance(input_schema, dict):
                    _sanitize_schema(input_schema)
        logger.debug(
            "Sanitized %d tool schemas for Anthropic strict mode "
            "(output_config.format active)",
            len(tools),
        )
        return request_kwargs

    Claude._prepare_request_kwargs = _patched  # type: ignore[method-assign]
    setattr(Claude, sentinel, True)


_install()
