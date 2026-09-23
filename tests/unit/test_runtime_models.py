"""Model resolution (D8): override → manifest hint in the catalog → default."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

import runtime.models as models_mod
from runtime.models import (
    ModelUnavailable,
    ModelWiring,
    model_ref,
    stored_model_id,
    swap_model,
)

CATALOG = ["anthropic:claude-default", "anthropic:claude-fast", "openai:gpt-x"]


class _Wiring(ModelWiring):
    """ModelWiring with the stored override in memory instead of Postgres."""

    def __init__(self, override: str | None = None) -> None:
        super().__init__()
        self._override = override

    def override(self, agent_id: str) -> str | None:
        return self._override


@pytest.fixture(autouse=True)
def _catalog(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(models_mod, "catalog_model_ids", lambda: list(CATALOG))
    monkeypatch.setattr(models_mod, "default_model_id", lambda: CATALOG[0])


@pytest.mark.parametrize(
    ("override", "hint", "resolved"),
    [
        ("openai:gpt-x", "anthropic:claude-fast", ("openai:gpt-x", "override")),
        (None, "anthropic:claude-fast", ("anthropic:claude-fast", "manifest")),
        (None, "anthropic:not-offered", ("anthropic:claude-default", "default")),
        (None, None, ("anthropic:claude-default", "default")),
    ],
)
def test_resolution_order(
    override: str | None, hint: str | None, resolved: tuple[str, str]
) -> None:
    assert _Wiring(override).resolve("order-holds", hint) == resolved


def test_set_refuses_a_model_outside_the_catalog() -> None:
    with pytest.raises(ModelUnavailable, match="not in this instance's catalog"):
        ModelWiring().set(SimpleNamespace(id=None), "a", "anthropic:elsewhere")  # type: ignore[arg-type]


def test_set_refuses_a_catalog_model_that_does_not_build(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _broken(model_id: str) -> Any:
        raise ValueError("no such provider")

    monkeypatch.setattr(models_mod, "build_model", _broken)
    with pytest.raises(ModelUnavailable, match="cannot be built: no such provider"):
        ModelWiring().set(SimpleNamespace(id=None), "a", "openai:gpt-x")  # type: ignore[arg-type]


def _manifest_config(**stamp: Any) -> dict[str, Any]:
    return {
        "model": {"id": "claude-default", "provider": "Anthropic"},
        "metadata": {"ixora": {"managed_by": "manifest", **stamp}},
        "ixora_definition": {"id": "order-holds"},
    }


def test_stored_model_id_resolves_manifest_agents(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[str, str | None]] = []

    class _Recording(_Wiring):
        def resolve(self, agent_id: str, hint: str | None) -> Any:
            seen.append((agent_id, hint))
            return "openai:gpt-x", "override"

    monkeypatch.setattr(models_mod, "get_model_wiring", lambda: _Recording())
    config = _manifest_config(model_hint="anthropic:claude-fast")
    assert stored_model_id(config) == "openai:gpt-x"
    assert seen == [("order-holds", "anthropic:claude-fast")]


@pytest.mark.parametrize(
    "config",
    [
        {"model": {"id": "m", "provider": "OpenAI"}},  # a Studio agent
        {"metadata": {"ixora": {"managed_by": "manifest"}}},  # no definition
        {"metadata": {"ixora": {"managed_by": "manifest"}}, "ixora_definition": {}},
    ],
)
def test_stored_model_id_leaves_other_configs_alone(config: dict[str, Any]) -> None:
    assert stored_model_id(config) is None


def test_model_ref() -> None:
    assert model_ref(SimpleNamespace(provider="Anthropic", id="claude-x")) == (
        "anthropic:claude-x"
    )
    assert model_ref({"provider": "IBM", "id": "granite"}) == "ibm:granite"
    assert model_ref("openai:gpt-x") == "openai:gpt-x"
    assert model_ref(None) is None


def test_swap_model_resyncs_a_pinned_memory_manager() -> None:
    manager = SimpleNamespace(model="old")
    agent = SimpleNamespace(model="old", memory_manager=manager)
    swap_model(agent, "new")
    assert (agent.model, manager.model) == ("new", "new")

    unpinned = SimpleNamespace(model=None)
    agent = SimpleNamespace(model="old", memory_manager=unpinned)
    swap_model(agent, "new")
    assert unpinned.model is None
