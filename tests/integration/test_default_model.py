"""The platform default model against real Postgres: ``PUT`` and ``DELETE
/models/default`` through :class:`runtime.models.ModelCatalog`, the refusals,
and another process following the stored value."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import inspect, insert, select
from sqlalchemy.engine import Engine

import agents.base as base
import agents.utils.web_context as web_context
import learning.factory as learning_factory
import runtime.models as models_mod
from auth.principals import Principal
from config import settings
from db.tables import model_catalog, runtime_settings
from runtime.models import (
    DefaultModel,
    ModelCatalog,
    ModelInUse,
    ModelNotInCatalog,
    ModelUnavailable,
    default_model,
    environment_default_model_id,
    sync_default_model,
)
from tests.integration.conftest import add_principal

NEW = "anthropic:claude-new"


@pytest.fixture(autouse=True)
def _environment(no_provider_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings.models, "endpoints", {})
    monkeypatch.setattr(settings.models, "configured_models", "")
    # This process has applied nothing yet.
    monkeypatch.setattr(models_mod, "_snapshot", None)
    monkeypatch.setattr(models_mod, "_warned", None)
    monkeypatch.setattr(models_mod, "_applied", None)
    monkeypatch.setattr(base, "_stored_default", None)


@pytest.fixture
def holder(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """One code-defined agent on the default; the learning and web hooks
    recorded instead of reaching the process-wide machine and provider."""
    agent = SimpleNamespace(model=base.get_model(), memory_manager=None)
    monkeypatch.setattr(
        models_mod,
        "all_code_components",
        lambda: [SimpleNamespace(obj=agent, default_model=agent.model)],
    )
    monkeypatch.setattr(learning_factory, "follow_default_model", lambda build: None)
    monkeypatch.setattr(web_context, "follow_default_model", lambda build: None)
    return agent


@pytest.fixture
def alice(bound_engine: Engine) -> Principal:
    person = Principal(id=uuid4(), name="alice", role="admin", is_admin=True)
    with bound_engine.begin() as tx:
        add_principal(tx, person.id, "alice", "admin")
    return person


@pytest.fixture
def catalog(bound_engine: Engine, alice: Principal) -> ModelCatalog:
    catalog = ModelCatalog(bound_engine)
    catalog.add(alice, NEW)
    return catalog


def test_the_table_exists(bound_engine: Engine) -> None:
    assert inspect(bound_engine).has_table("runtime_settings", schema="ixora")


def test_set_stores_the_default_and_applies_it_at_once(
    catalog: ModelCatalog, alice: Principal, bound_engine: Engine, holder: Any
) -> None:
    assert default_model() == DefaultModel(
        environment_default_model_id(), "environment"
    )

    previous = catalog.set_default(alice, NEW)

    assert previous == environment_default_model_id()
    assert default_model() == DefaultModel(NEW, "api")
    assert holder.model.id == "claude-new"  # no restart, no wait
    with bound_engine.connect() as db:
        row = db.execute(select(runtime_settings)).one()
    assert (row.key, row.value, row.updated_by) == (
        "default_model",
        {"model": NEW},
        alice.id,
    )
    assert catalog.set_default(alice, environment_default_model_id()) == NEW


def test_clear_returns_to_the_environment_default(
    catalog: ModelCatalog, alice: Principal, holder: Any
) -> None:
    catalog.set_default(alice, NEW)

    catalog.clear_default(alice)
    catalog.clear_default(alice)  # nothing stored: still fine

    assert default_model() == DefaultModel(
        environment_default_model_id(), "environment"
    )
    assert holder.model.id == environment_default_model_id().split(":", 1)[1]


def test_a_model_outside_the_catalog_is_refused(
    catalog: ModelCatalog, alice: Principal
) -> None:
    with pytest.raises(ModelNotInCatalog) as refused:
        catalog.set_default(alice, "openai:gpt-x")

    assert str(refused.value) == (
        "Model 'openai:gpt-x' is not in this instance's catalog. Add it first: "
        "ixora models add openai:gpt-x"
    )


def test_a_catalog_model_that_does_not_build_is_refused(
    catalog: ModelCatalog, alice: Principal, bound_engine: Engine
) -> None:
    with bound_engine.begin() as tx:  # watsonx is not installed
        tx.execute(insert(model_catalog).values(model="ibm:granite"))

    with pytest.raises(ModelUnavailable, match="cannot be built"):
        catalog.set_default(alice, "ibm:granite")


def test_the_catalog_row_is_checked_again_in_the_write(
    catalog: ModelCatalog, alice: Principal, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The model passed the first check, but its row is gone at the write."""
    listed = [SimpleNamespace(model="anthropic:claude-removed")]
    monkeypatch.setattr(models_mod, "catalog_entries", lambda engine: listed)

    with pytest.raises(ModelNotInCatalog):
        catalog.set_default(alice, "anthropic:claude-removed")


def test_the_default_cannot_be_removed_until_it_changes(
    catalog: ModelCatalog, alice: Principal, holder: Any
) -> None:
    catalog.set_default(alice, NEW)

    with pytest.raises(ModelInUse) as refused:
        catalog.remove(alice, NEW)
    assert refused.value.agent_ids == []
    assert f"Model '{NEW}' is this instance's default model" in str(refused.value)

    catalog.clear_default(alice)
    catalog.remove(alice, NEW)


def test_another_process_follows_the_stored_default(
    catalog: ModelCatalog, alice: Principal, bound_engine: Engine, holder: Any
) -> None:
    """Another process wrote the row: this one applies it on its next poll."""
    with bound_engine.begin() as tx:
        tx.execute(
            insert(runtime_settings).values(
                key="default_model", value={"model": NEW}, updated_by=alice.id
            )
        )

    sync_default_model(fresh=True)

    assert holder.model.id == "claude-new"
    assert base.get_model().id == "claude-new"  # later builds too


def test_a_stored_default_that_left_the_catalog_falls_back(
    alice: Principal, bound_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    with bound_engine.begin() as tx:
        tx.execute(
            insert(runtime_settings).values(
                key="default_model", value={"model": "openai:gone"}
            )
        )

    assert default_model(fresh=True).source == "environment"
    assert "'openai:gone' is no longer in the catalog" in caplog.text
