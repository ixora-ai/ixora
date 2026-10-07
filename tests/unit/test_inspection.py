"""How ``GET /agents/{id}/inspect`` shows a setting's value
(:func:`runtime.inspection._shown`)."""

from __future__ import annotations

from enum import Enum

from agno.models.openai import OpenAIChat
from pydantic import BaseModel

from runtime.inspection import _shown


class _Color(Enum):
    RED = "red"


class _Answer(BaseModel):
    text: str


class _Named:
    name = "web"


class _Plain:
    pass


def test_values_are_shown_as_json() -> None:
    assert _shown({"a": (_Color.RED, 1, None)}) == {"a": ["red", 1, None]}
    assert _shown(_Answer) == "_Answer"
    assert _shown([_Named(), _Plain(), len]) == ["web", "_Plain", "len"]


def test_a_model_is_shown_as_agno_stores_it() -> None:
    model = OpenAIChat(
        id="gpt-x", api_key="sk-not-shown", base_url="http://llm.internal:4000"
    )

    assert _shown(model) == {"id": "gpt-x", "name": "OpenAIChat", "provider": "OpenAI"}
