"""Platform Builder's Studio tools refuse a reserved id to a non-admin, named
or minted from the name, as ``agents apply`` and ``POST /components`` do."""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import pytest
from agno.tools.studio import StudioTools

from app.company import _BuilderStudioTools
from auth.context import current_principal
from auth.principals import Principal


@pytest.fixture
def studio(monkeypatch: pytest.MonkeyPatch) -> _BuilderStudioTools:
    from agno.utils.string import generate_component_id_from_name

    def mint(self: Any, name: str, component_id: Any, kind: str, actor: Any = None):
        return component_id or generate_component_id_from_name(name), None

    monkeypatch.setattr(StudioTools, "_mint_component_id", mint)
    return _BuilderStudioTools.__new__(_BuilderStudioTools)


@pytest.mark.parametrize(
    ("name", "component_id"), [("x", "ibmi-agent"), ("IBMi Agent", None)]
)
@pytest.mark.parametrize("kind", ["agent", "team", "workflow"])
def test_a_member_cannot_take_a_reserved_id(
    studio: _BuilderStudioTools, name: str, component_id: str | None, kind: str
) -> None:
    token = current_principal.set(Principal(uuid4(), "devuser", "member", False))
    try:
        found, error = studio._mint_component_id(name, component_id, kind)
        assert found is None
        assert json.loads(error)["error"]["details"]["reason"] == "agent_id_reserved"
        assert studio._mint_component_id("mine", None, kind) == ("mine", None)
    finally:
        current_principal.reset(token)
    token = current_principal.set(Principal(uuid4(), "admin", "admin", True))
    try:
        assert studio._mint_component_id(name, component_id, kind) == (
            "ibmi-agent",
            None,
        )
    finally:
        current_principal.reset(token)
