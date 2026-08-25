"""Pin the Anthropic strict-tools monkey-patch to agno 3.0's request shape.

agno 3.0 moved Claude structured output from the flat ``output_format``
request key into nested ``output_config.format``. The patch in
``app/_anthropic_strict_tools.py`` keys its guard off that field, so a stale
key silently turns the sanitizer into a no-op and the Anthropic 400s it was
written to fix come back. These tests pin both branches.

Network-free: only ``Claude._prepare_request_kwargs`` is exercised, which
builds request kwargs locally and never constructs an API client.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

import app._anthropic_strict_tools  # noqa: F401  — installs the patch on import
from agno.models.anthropic.claude import Claude

# Structured-output-capable model id, matching tests/test_structured_outputs.py.
MODEL_ID = "claude-sonnet-4-6"


class _Answer(BaseModel):
    answer: str


def _tools() -> list[dict[str, Any]]:
    """A raw Pydantic-derived tool schema carrying keywords Anthropic rejects."""
    return [
        {
            "type": "function",
            "function": {
                "name": "t",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "limit": {"type": "integer", "minimum": 1, "maximum": 100}
                    },
                },
            },
        }
    ]


def test_sanitizes_tool_schemas_when_output_config_format_set() -> None:
    """With a response format, numeric constraints are stripped from tools."""
    request_kwargs = Claude(id=MODEL_ID)._prepare_request_kwargs(
        "", tools=_tools(), response_format=_Answer
    )

    assert request_kwargs["output_config"]["format"]["type"] == "json_schema"

    limit = request_kwargs["tools"][0]["input_schema"]["properties"]["limit"]
    assert "minimum" not in limit
    assert "maximum" not in limit
    assert limit["type"] == "integer"


def test_keeps_tool_schemas_without_response_format() -> None:
    """Without a response format the patch returns early and touches nothing."""
    request_kwargs = Claude(id=MODEL_ID)._prepare_request_kwargs("", tools=_tools())

    assert not (request_kwargs.get("output_config") or {}).get("format")

    limit = request_kwargs["tools"][0]["input_schema"]["properties"]["limit"]
    assert limit["minimum"] == 1
    assert limit["maximum"] == 100
