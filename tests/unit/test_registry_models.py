"""Unit tests for registry model entries (``IXORA_MODELS`` catalog parsing)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import registry.models as models_mod
from config import settings


@pytest.fixture
def fake_get_model(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replace the resolver seam with a recorder; returns the call log.

    Mirrors ``agents.base.get_model``'s signature: ``model_id=None`` resolves
    the default for the requested variant (the real default path never raises
    — its built-in fallback is unit-tested in test_model_endpoints.py).
    """
    calls: list[str] = []

    def _fake(
        model_id: str | None = None,
        *,
        team: bool = False,
        leader: bool = False,
    ) -> SimpleNamespace:
        mid = model_id
        if mid is None:
            if leader:
                mid = models_mod.DEFAULT_LEADER_MODEL_ID
            elif team:
                mid = models_mod.DEFAULT_TEAM_MODEL_ID
            else:
                mid = models_mod.DEFAULT_MODEL_ID
        calls.append(mid)
        if mid.startswith("bogus:"):
            raise ValueError(f"unknown provider in {mid!r}")
        provider, _, ident = mid.partition(":")
        return SimpleNamespace(id=ident, provider=provider)

    monkeypatch.setattr(models_mod, "_get_model", _fake)
    return calls


def _set_configured(monkeypatch: pytest.MonkeyPatch, value: str | None) -> None:
    monkeypatch.setattr(settings.models, "configured_models", value)


def test_ixora_models_env_alias_binds(monkeypatch: pytest.MonkeyPatch) -> None:
    """IXORA_MODELS is the cross-repo contract with ixora-cli — prove the
    pydantic alias actually binds it (no .env file involvement)."""
    from config.models import ModelSettings

    monkeypatch.setenv("IXORA_MODELS", "openai:gpt-4o,anthropic:claude-x")

    fresh = ModelSettings(_env_file=None)

    assert fresh.configured_models == "openai:gpt-4o,anthropic:claude-x"


def test_configured_model_ids_parses_csv(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_configured(monkeypatch, " anthropic:claude-x , ,openai:gpt-y,")

    assert models_mod.configured_model_ids() == [
        "anthropic:claude-x",
        "openai:gpt-y",
    ]


def test_configured_model_ids_empty_when_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_configured(monkeypatch, None)

    assert models_mod.configured_model_ids() == []


def test_create_model_entries_appends_configured_models(
    monkeypatch: pytest.MonkeyPatch, fake_get_model: list[str]
) -> None:
    _set_configured(monkeypatch, "openai:gpt-y")
    monkeypatch.setattr(models_mod, "DEFAULT_MODEL_ID", "anthropic:claude-a")
    monkeypatch.setattr(models_mod, "DEFAULT_TEAM_MODEL_ID", "anthropic:claude-b")
    # Leader inherits the base model by default (dedups against claude-a).
    monkeypatch.setattr(models_mod, "DEFAULT_LEADER_MODEL_ID", "anthropic:claude-a")

    entries = models_mod.create_model_entries()

    assert [entry.id for entry in entries] == ["claude-a", "claude-b", "gpt-y"]


def test_create_model_entries_dedupes_against_defaults(
    monkeypatch: pytest.MonkeyPatch, fake_get_model: list[str]
) -> None:
    _set_configured(monkeypatch, "anthropic:claude-a,openai:gpt-y,openai:gpt-y")
    monkeypatch.setattr(models_mod, "DEFAULT_MODEL_ID", "anthropic:claude-a")
    monkeypatch.setattr(models_mod, "DEFAULT_TEAM_MODEL_ID", "anthropic:claude-b")
    # Leader inherits the base model by default (dedups against claude-a).
    monkeypatch.setattr(models_mod, "DEFAULT_LEADER_MODEL_ID", "anthropic:claude-a")

    entries = models_mod.create_model_entries()

    assert [entry.id for entry in entries] == ["claude-a", "claude-b", "gpt-y"]
    assert fake_get_model.count("anthropic:claude-a") == 1


def test_create_model_entries_skips_malformed_configured_entries(
    monkeypatch: pytest.MonkeyPatch, fake_get_model: list[str]
) -> None:
    _set_configured(monkeypatch, "bogus:nope,openai:gpt-y")
    monkeypatch.setattr(models_mod, "DEFAULT_MODEL_ID", "anthropic:claude-a")
    monkeypatch.setattr(models_mod, "DEFAULT_TEAM_MODEL_ID", "anthropic:claude-b")
    # Leader inherits the base model by default (dedups against claude-a).
    monkeypatch.setattr(models_mod, "DEFAULT_LEADER_MODEL_ID", "anthropic:claude-a")

    entries = models_mod.create_model_entries()

    assert [entry.id for entry in entries] == ["claude-a", "claude-b", "gpt-y"]


def test_create_model_entries_registers_divergent_leader(
    monkeypatch: pytest.MonkeyPatch, fake_get_model: list[str]
) -> None:
    """An overridden leader model registers as its own entry so it shows up in
    GET /models and the Registry."""
    _set_configured(monkeypatch, None)
    monkeypatch.setattr(models_mod, "DEFAULT_MODEL_ID", "anthropic:claude-a")
    monkeypatch.setattr(models_mod, "DEFAULT_TEAM_MODEL_ID", "anthropic:claude-a")
    monkeypatch.setattr(models_mod, "DEFAULT_LEADER_MODEL_ID", "anthropic:claude-opus")

    entries = models_mod.create_model_entries()

    assert [entry.id for entry in entries] == ["claude-a", "claude-opus"]
