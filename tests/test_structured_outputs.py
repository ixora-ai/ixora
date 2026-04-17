"""Verify that Claude Sonnet 4.6 supports structured outputs.

Historically, Agno's `_supports_structured_outputs()` in
`agno/models/anthropic/claude.py` blocked claude-sonnet-4-6 / claude-opus-4-6
because the pattern check only allowed claude-sonnet-4-5. Fixed upstream in
agno 2.5.17 (NON_STRUCTURED_OUTPUT_PREFIXES / NON_STRUCTURED_OUTPUT_ALIASES).

These tests assert the fix is intact end-to-end: direct Anthropic API calls
prove the 4.6 models accept structured outputs, and a unit test asserts
Agno's native check returns True for 4.6 without any monkey-patching.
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


def test_agno_native_structured_outputs_support():
    """Verify Agno's native check (no monkey-patching) recognizes 4.6 models.

    Agno 2.5.17+ replaced the old NON_STRUCTURED_OUTPUT_MODELS blocklist with
    NON_STRUCTURED_OUTPUT_PREFIXES / NON_STRUCTURED_OUTPUT_ALIASES. This test
    guards against a regression that would re-block claude-sonnet-4-6 /
    claude-opus-4-6.
    """
    from agno.models.anthropic import Claude

    # 4.6 models — must be True
    assert Claude(id="claude-sonnet-4-6")._supports_structured_outputs()
    assert Claude(id="claude-opus-4-6")._supports_structured_outputs()

    # 4.5 models — must still be True
    assert Claude(id="claude-sonnet-4-5-20250929")._supports_structured_outputs()
    assert Claude(id="claude-haiku-4-5-20251001")._supports_structured_outputs()

    # Pre-4.5 sonnet — must still be False
    assert not Claude(id="claude-sonnet-4-20250514")._supports_structured_outputs()
    assert not Claude(id="claude-sonnet-4")._supports_structured_outputs()

    # Legacy claude-3-* — must still be False
    assert not Claude(id="claude-3-5-sonnet-20241022")._supports_structured_outputs()
    assert not Claude(id="claude-3-haiku-20240307")._supports_structured_outputs()
