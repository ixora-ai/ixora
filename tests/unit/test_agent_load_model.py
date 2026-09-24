"""A stored agent's model is built before agno rehydrates it (``app._agent_load``)."""

from __future__ import annotations

from typing import Any

import pytest
from agno.agent import Agent
from agno.models.anthropic import Claude
from agno.models.openai import OpenAIChat

import app._agent_load  # noqa: F401 — installs the from_dict patch
import runtime.models as models_mod


@pytest.fixture
def built(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """``build_model`` returns a marked live model and records its argument."""
    seen: list[str] = []

    def _build(model_id: str) -> Any:
        seen.append(model_id)
        model = OpenAIChat(id=model_id.split(":", 1)[1], api_key="sk-not-required")
        model.name = model.provider = "live"
        return model

    monkeypatch.setattr(models_mod, "build_model", _build)
    return seen


def _manifest_config() -> dict[str, Any]:
    return {
        "id": "order-holds",
        "name": "Order Holds",
        "model": {"id": "claude-old", "provider": "Anthropic", "name": "Claude"},
        "metadata": {"ixora": {"managed_by": "manifest"}},
        "ixora_definition": {"id": "order-holds"},
    }


def test_the_config_handed_to_agno_carries_the_live_model(
    monkeypatch: pytest.MonkeyPatch, built: list[str]
) -> None:
    monkeypatch.setattr(
        models_mod.ModelWiring,
        "candidates",
        lambda self, agent_id, hint: [("vllm-lab:llama", "override")],
    )

    agent = Agent.from_dict(_manifest_config())

    assert (agent.model.provider, agent.model.id) == ("live", "llama")
    assert built == ["vllm-lab:llama"]


def test_a_build_failure_passes_the_stored_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _broken(model_id: str) -> Any:
        raise ValueError("no such provider")

    monkeypatch.setattr(models_mod, "build_model", _broken)
    config = _manifest_config()
    config.pop("metadata")  # a Studio agent: its stored model dict

    agent = Agent.from_dict(config)

    assert isinstance(agent.model, Claude)
    assert agent.model.id == "claude-old"


@pytest.mark.parametrize(
    ("provider", "expected"),
    [("Anthropic", "anthropic:claude-x"), ("vllm-lab", "vllm-lab:claude-x")],
)
def test_other_configs_naming_a_model_provider_are_built(
    built: list[str], provider: str, expected: str
) -> None:
    config = {"id": "studio", "model": {"id": "claude-x", "provider": provider}}

    agent = Agent.from_dict(config)

    assert agent.model.provider == "live"
    assert built == [expected]


def test_another_agno_provider_is_left_to_agno(built: list[str]) -> None:
    config = {"id": "studio", "model": {"id": "llama3", "provider": "Ollama"}}

    agent = Agent.from_dict(config)

    assert type(agent.model).__name__ == "Ollama"
    assert built == []
