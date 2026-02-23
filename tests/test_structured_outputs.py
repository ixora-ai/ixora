"""Verify that Claude Sonnet 4.6 supports structured outputs.

Demonstrates the issue: Agno's `_supports_structured_outputs()` in
`agno/models/anthropic/claude.py:192` blocks claude-sonnet-4-6 because
the pattern check only allows claude-sonnet-4-5.

This test calls the Anthropic API directly to prove the model supports
structured outputs, confirming the Agno check is wrong.
"""

import json
import os

import anthropic
import pytest
from pydantic import BaseModel


class ContactInfo(BaseModel):
    name: str
    email: str
    role: str


@pytest.fixture
def client():
    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        pytest.skip("ANTHROPIC_API_KEY not set")
    return anthropic.Anthropic(api_key=api_key)


def test_sonnet_46_json_output(client: anthropic.Anthropic):
    """claude-sonnet-4-6 supports JSON output with output_config.format."""
    response = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=256,
        messages=[
            {
                "role": "user",
                "content": "Extract: John Smith (john@example.com) is a software engineer.",
            }
        ],
        output_config={
            "format": {
                "type": "json_schema",
                "schema": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "email": {"type": "string"},
                        "role": {"type": "string"},
                    },
                    "required": ["name", "email", "role"],
                    "additionalProperties": False,
                },
            }
        },
    )

    block = response.content[0]
    assert block.type == "text"
    data = json.loads(block.text)  # type: ignore[union-attr]
    assert data["name"] == "John Smith"
    assert data["email"] == "john@example.com"
    assert "engineer" in data["role"].lower()


def test_sonnet_46_strict_tool_use(client: anthropic.Anthropic):
    """claude-sonnet-4-6 supports strict: true on tool definitions."""
    response = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=256,
        messages=[
            {
                "role": "user",
                "content": "What is the weather in San Francisco?",
            }
        ],
        tools=[
            {
                "name": "get_weather",
                "description": "Get current weather for a location",
                "strict": True,
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "location": {"type": "string"},
                        "unit": {"type": "string", "enum": ["celsius", "fahrenheit"]},
                    },
                    "required": ["location", "unit"],
                    "additionalProperties": False,
                },
            }
        ],
        tool_choice={"type": "tool", "name": "get_weather"},
    )

    tool_block = next(b for b in response.content if b.type == "tool_use")
    assert tool_block.name == "get_weather"
    assert "location" in tool_block.input
    assert tool_block.input["unit"] in ("celsius", "fahrenheit")


def test_sonnet_46_pydantic_parse(client: anthropic.Anthropic):
    """claude-sonnet-4-6 works with client.messages.parse() and Pydantic."""
    response = client.messages.parse(
        model="claude-sonnet-4-6",
        max_tokens=256,
        messages=[
            {
                "role": "user",
                "content": "Extract: Jane Doe (jane@corp.io) is a product manager.",
            }
        ],
        output_format=ContactInfo,
    )

    assert response.parsed_output is not None
    assert response.parsed_output.name == "Jane Doe"
    assert response.parsed_output.email == "jane@corp.io"


def test_agno_patch_enables_sonnet_46():
    """Verify the monkey patch fixes Agno's incorrect block on 4.6 models.

    Without the patch, agno/models/anthropic/claude.py:192 blocks claude-sonnet-4-6
    because it only allows claude-sonnet-4-5. The patch in
    app/_patch_agno_structured_outputs.py replaces the check.
    """
    import app._patch_agno_structured_outputs  # noqa: F401

    from agno.models.anthropic import Claude

    # 4.6 models — should be True after patch
    assert Claude(id="claude-sonnet-4-6")._supports_structured_outputs()
    assert Claude(id="claude-opus-4-6")._supports_structured_outputs()

    # 4.5 models — should still be True
    assert Claude(id="claude-sonnet-4-5-20250929")._supports_structured_outputs()
    assert Claude(id="claude-haiku-4-5-20251001")._supports_structured_outputs()

    # Pre-4.5 sonnet — should still be False
    assert not Claude(id="claude-sonnet-4-20250514")._supports_structured_outputs()
    assert not Claude(id="claude-sonnet-4")._supports_structured_outputs()

    # Legacy claude-3-* — should still be False
    assert not Claude(id="claude-3-5-sonnet-20241022")._supports_structured_outputs()
    assert not Claude(id="claude-3-haiku-20240307")._supports_structured_outputs()
