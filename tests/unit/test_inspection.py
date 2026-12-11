"""How ``GET /agents/{id}/inspect`` shows a setting's value
(:func:`runtime.inspection._shown`)."""

from __future__ import annotations

from enum import Enum

from agno.agent import Agent
from agno.models.openai import OpenAIChat
from pydantic import BaseModel

from runtime.agents import StoredAgent
from runtime.inspection import _shown, inspect_view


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


def test_manifest_roles_are_shown_with_the_manifest_as_source() -> None:
    """A role that runs comes from the manifest; one that is off shows agno's
    default (``None``)."""
    config = {
        "metadata": {"ixora": {"managed_by": "manifest"}},
        "ixora_definition": {
            "reasoning_model": "openai:o3",
            "followup_model": "openai:gpt-mini",
        },
    }
    definition = StoredAgent(
        id="t", name="T", version=1, config=config, ixora={"managed_by": "manifest"}
    )
    agent = Agent(
        id="t",
        reasoning_model=OpenAIChat(id="o3", api_key="sk-not-shown"),
        followups=False,
    )

    view = inspect_view("t", agent, definition, "default")
    settings = {s.name: s for s in view.settings}

    reasoning = settings["reasoning_model"]
    assert (reasoning.section, reasoning.source) == ("model", "manifest")
    assert reasoning.value["id"] == "o3"
    followup = settings["followup_model"]
    assert (followup.section, followup.value, followup.source) == (
        "model",
        None,
        "default",
    )


def test_a_manifest_agents_offloading_is_shown_with_its_tools() -> None:
    from filesystems.offload import ManifestResultStore

    config = {"metadata": {"ixora": {"managed_by": "manifest"}}}
    definition = StoredAgent(
        id="t", name="T", version=1, config=config, ixora={"managed_by": "manifest"}
    )
    agent = Agent(
        id="t",
        offload_tool_results=ManifestResultStore(
            default=False,
            tools=["list_orders"],
            yaml_tools=["open_holds"],
            threshold_chars=4000,
        ),
    )

    view = inspect_view("t", agent, definition, "default")
    offload = {s.name: s for s in view.settings}["offload_tool_results"]

    assert (offload.section, offload.source, offload.default) == (
        "tools",
        "manifest",
        None,
    )
    assert offload.value == {
        "default": False,
        "tools": ["list_orders"],
        "yaml_tools": ["open_holds"],
        "threshold_chars": 4000,
    }
