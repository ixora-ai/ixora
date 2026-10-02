"""The model catalog against real Postgres: the environment's entries plus the
rows admins add, read on every check with no cache."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import inspect, insert
from sqlalchemy.engine import Engine

import runtime.models as models_mod
from auth.principals import Principal
from config import settings
from db.tables import agent_wiring, model_providers
from runtime.models import (
    ModelCatalog,
    ModelFromEnvironment,
    ModelInUse,
    ModelNotFound,
    ModelUnavailable,
    ModelWiring,
    catalog_entries,
    catalog_model_ids,
    default_model_id,
)
from tests.integration.conftest import add_principal


@pytest.fixture(autouse=True)
def _environment(no_provider_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings.models, "endpoints", {})
    monkeypatch.setattr(settings.models, "configured_models", "openai:from-env")


@pytest.fixture
def alice(bound_engine: Engine) -> Principal:
    person = Principal(id=uuid4(), name="alice", role="admin", is_admin=True)
    with bound_engine.begin() as tx:
        add_principal(tx, person.id, "alice", "admin")
    return person


@pytest.fixture
def catalog(bound_engine: Engine) -> ModelCatalog:
    return ModelCatalog(bound_engine)


def test_the_table_exists(bound_engine: Engine) -> None:
    assert inspect(bound_engine).has_table("model_catalog", schema="ixora")


def test_an_added_model_is_in_the_catalog_at_once(
    catalog: ModelCatalog, alice: Principal
) -> None:
    entry, action = catalog.add(alice, "openai:gpt-4.1")

    assert action == "created"
    assert (entry.source, entry.added_by) == ("api", "alice")
    assert entry.added_at is not None
    assert catalog_model_ids()[-1] == "openai:gpt-4.1"
    [row] = [e for e in catalog_entries() if e.model == "openai:gpt-4.1"]
    assert (row.source, row.added_by) == ("api", "alice")


def test_adding_twice_is_unchanged(catalog: ModelCatalog, alice: Principal) -> None:
    catalog.add(alice, "openai:gpt-4.1")

    entry, action = catalog.add(alice, "openai:gpt-4.1")

    assert action == "unchanged"
    assert catalog_model_ids().count("openai:gpt-4.1") == 1
    assert entry.added_by == "alice"


def test_an_environment_entry_is_unchanged_and_cannot_be_removed(
    catalog: ModelCatalog, alice: Principal
) -> None:
    entry, action = catalog.add(alice, "openai:from-env")
    assert (entry.source, action) == ("environment", "unchanged")

    with pytest.raises(ModelFromEnvironment, match="IXORA_MODELS"):
        catalog.remove(alice, "openai:from-env")
    with pytest.raises(ModelFromEnvironment, match="instance default"):
        catalog.remove(alice, default_model_id())


def test_a_model_that_does_not_build_is_unavailable(
    catalog: ModelCatalog, alice: Principal
) -> None:
    with pytest.raises(ModelUnavailable, match="cannot be built"):
        catalog.add(alice, "ibm:granite")  # watsonx is not installed


def test_an_unknown_prefix_needs_a_stored_provider(
    catalog: ModelCatalog, alice: Principal, bound_engine: Engine
) -> None:
    with pytest.raises(ModelUnavailable) as refused:
        catalog.add(alice, "vllm-lab:llama")
    assert str(refused.value) == (
        "No model provider 'vllm-lab' on this instance. An admin adds one: "
        "ixora models providers add vllm-lab --base-url <url>"
    )

    with bound_engine.begin() as tx:
        tx.execute(
            insert(model_providers).values(
                id=uuid4(), name="vllm-lab", base_url="http://gpu:8000/v1"
            )
        )
    assert catalog.add(alice, "vllm-lab:llama")[1] == "created"
    # A built-in or agno prefix needs no provider row.
    assert catalog.add(alice, "google:gemini-x")[1] == "created"
    assert catalog.add(alice, "ollama:llama3")[1] == "created"


def test_a_missing_model_is_not_found(catalog: ModelCatalog, alice: Principal) -> None:
    with pytest.raises(ModelNotFound):
        catalog.remove(alice, "openai:never-added")


def test_an_override_blocks_the_remove_until_it_is_cleared(
    catalog: ModelCatalog,
    alice: Principal,
    bound_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    code_agent = SimpleNamespace(
        obj=SimpleNamespace(model=None, memory_manager=None), default_model=None
    )

    def _components(agent_id: str) -> list[Any]:
        return [code_agent] if agent_id == "order-holds" else []

    monkeypatch.setattr(models_mod, "code_components", _components)
    catalog.add(alice, "openai:gpt-4.1")
    wiring = ModelWiring(bound_engine)
    wiring.set(alice, "order-holds", "openai:gpt-4.1")
    with bound_engine.begin() as tx:  # an orphan row blocks nothing
        tx.execute(insert(agent_wiring).values(agent_id="gone", model="openai:gpt-4.1"))

    with pytest.raises(ModelInUse) as refused:
        catalog.remove(alice, "openai:gpt-4.1")
    assert refused.value.agent_ids == ["order-holds"]
    assert str(refused.value) == (
        "Model 'openai:gpt-4.1' is set on agents order-holds with 'ixora agents "
        "set-model'. Change or clear those first (--clear)."
    )

    wiring.clear("order-holds")
    catalog.remove(alice, "openai:gpt-4.1")

    assert "openai:gpt-4.1" not in catalog_model_ids()


def test_set_model_rechecks_the_catalog_row(
    catalog: ModelCatalog, alice: Principal, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``catalog_model`` passed, but the row is gone when the write runs."""
    monkeypatch.setattr(models_mod, "catalog_model", lambda model: None)

    with pytest.raises(ModelUnavailable, match="not in this instance's catalog"):
        ModelWiring().set(alice, "order-holds", "openai:removed")
