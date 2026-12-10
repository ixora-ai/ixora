"""The approval mode against real Postgres (:class:`runtime.approvals.
ApprovalWiring`): an agent's own setting in ``ixora.agent_wiring``, the
instance default in ``ixora.runtime_settings``, read with no cache.

- An agent's setting wins over the default; clearing it brings the default
  back. Setting or clearing it keeps the agent's model override, and
  clearing the model override keeps the approval mode.
- An owner's bypass (``approval_for``) applies to the owner's runs only.
- An unknown stored value runs ``confirm``.
- A deleted agent's mode does not pass to a later agent with its id.
"""

from __future__ import annotations

from types import SimpleNamespace

from uuid import uuid4

import pytest
from sqlalchemy import insert, select, update
from sqlalchemy.engine import Engine

import runtime.models as models_mod
from auth.principals import Principal
from config import settings
from db.tables import agent_wiring, runtime_settings
from runtime.approvals import APPROVAL_MODE_KEY, ApprovalWiring
from runtime.models import ModelWiring
from tests.integration.conftest import add_principal


@pytest.fixture
def admin(bound_engine: Engine) -> Principal:
    person = Principal(id=uuid4(), name="admin", role="admin", is_admin=True)
    with bound_engine.begin() as tx:
        add_principal(tx, person.id, "admin", "admin")
    return person


@pytest.fixture
def wiring(bound_engine: Engine) -> ApprovalWiring:
    return ApprovalWiring(bound_engine)


def test_the_builtin_default_is_confirm(wiring: ApprovalWiring) -> None:
    assert wiring.default() == ("confirm", "builtin")
    assert wiring.effective_mode("order-holds") == ("confirm", "default")
    assert wiring.modes_of([]) == {}


def test_the_default_is_stored_and_cleared(
    wiring: ApprovalWiring, admin: Principal, bound_engine: Engine
) -> None:
    assert wiring.set_default(admin, "bypass") == "confirm"
    assert wiring.set_default(admin, "bypass") == "bypass"
    assert wiring.default() == ("bypass", "api")
    assert wiring.effective_mode("order-holds") == ("bypass", "default")
    with bound_engine.connect() as db:
        row = db.execute(
            select(runtime_settings).where(runtime_settings.c.key == APPROVAL_MODE_KEY)
        ).one()
    assert (row.value, row.updated_by) == ({"mode": "bypass"}, admin.id)

    wiring.clear_default(admin)
    wiring.clear_default(admin)  # a no-op
    assert wiring.default() == ("confirm", "builtin")


def test_an_agents_mode_wins_over_the_default(
    wiring: ApprovalWiring, admin: Principal, bound_engine: Engine
) -> None:
    wiring.set_default(admin, "bypass")
    wiring.set(admin, "order-holds", "confirm")

    assert wiring.modes_of(["order-holds", "ibmi-agent"]) == {
        "order-holds": ("confirm", "override"),
        "ibmi-agent": ("bypass", "default"),
    }
    with bound_engine.connect() as db:
        row = db.execute(select(agent_wiring)).one()
    assert (row.approval_mode, row.approval_set_by) == ("confirm", admin.id)
    assert row.approval_set_at is not None

    wiring.clear(admin, "order-holds")
    assert wiring.effective_mode("order-holds") == ("bypass", "default")
    with bound_engine.connect() as db:
        assert db.execute(select(agent_wiring)).all() == []


def test_an_owners_bypass_applies_to_the_owners_runs_only(
    wiring: ApprovalWiring, admin: Principal, bound_engine: Engine
) -> None:
    wiring.set(admin, "order-holds", "bypass", only_for="devuser")

    assert wiring.effective_mode("order-holds", "devuser") == ("bypass", "override")
    assert wiring.effective_mode("order-holds", "opsuser") == ("confirm", "default")
    assert wiring.modes_of(["order-holds"]) == {"order-holds": ("confirm", "default")}

    wiring.set(admin, "order-holds", "confirm")
    assert wiring.effective_mode("order-holds", "opsuser") == ("confirm", "override")
    with bound_engine.connect() as db:
        assert db.execute(select(agent_wiring.c.approval_for)).scalar_one() is None

    wiring.set(admin, "order-holds", "bypass", only_for="devuser")
    wiring.clear(admin, "order-holds")
    with bound_engine.connect() as db:
        assert db.execute(select(agent_wiring)).all() == []


def test_an_unknown_stored_value_runs_confirm(
    wiring: ApprovalWiring, admin: Principal, bound_engine: Engine
) -> None:
    wiring.set(admin, "order-holds", "bypass")
    with bound_engine.begin() as db:
        db.execute(update(agent_wiring).values(approval_mode="auto-reads"))
        db.execute(
            insert(runtime_settings).values(
                key=APPROVAL_MODE_KEY, value={"mode": "auto-reads"}
            )
        )

    assert wiring.effective_mode("order-holds") == ("confirm", "override")
    assert wiring.default() == ("confirm", "api")


@pytest.fixture
def catalog(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(models_mod, "catalog_model_ids", lambda: ["openai:gpt-4o"])
    monkeypatch.setattr(settings.models, "configured_models", "openai:gpt-4o")


def test_the_model_override_and_the_mode_are_cleared_apart(
    wiring: ApprovalWiring, admin: Principal, bound_engine: Engine, catalog: None
) -> None:
    models = ModelWiring(engine=bound_engine)
    models.set(admin, "order-holds", "openai:gpt-4o")
    wiring.set(admin, "order-holds", "bypass")

    models.clear("order-holds")
    assert wiring.effective_mode("order-holds") == ("bypass", "override")
    assert models.override("order-holds") is None

    models.set(admin, "order-holds", "openai:gpt-4o")
    wiring.clear(admin, "order-holds")
    assert models.override("order-holds") == "openai:gpt-4o"

    models.clear("order-holds")
    with bound_engine.connect() as db:
        assert db.execute(select(agent_wiring)).all() == []


def test_a_deleted_agents_mode_does_not_pass_to_a_new_agent_with_its_id(
    wiring: ApprovalWiring,
    admin: Principal,
    bound_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deleting a stored agent (agno's DELETE /components, or archiving it)
    forgets its wiring (``sources.service.forget_sources``)."""
    import sources.service as sources_mod

    wiring.set(admin, "order-holds", "bypass")
    monkeypatch.setattr(sources_mod, "get_engine", lambda: bound_engine)
    monkeypatch.setattr(
        sources_mod,
        "get_sources_service",
        lambda: SimpleNamespace(forget=lambda _: None),
    )

    sources_mod.forget_sources("order-holds")

    assert wiring.effective_mode("order-holds") == ("confirm", "default")
