"""``GET /catalog`` and ``GET /catalog/{id}``: the ixora/v3 manifests of the
built-in agents; and the reserved ids, which only an admin applies (403
``agent_id_reserved``)."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.catalog import CATALOG_DIR, catalog_router
from runtime.agents import MANAGED_BY, StoredAgent
from tests.fixtures.manifests import load_bundle
from tests.http.conftest import Callers
from tests.http.test_manifest_router import (  # noqa: F401 (fixtures)
    ADAM,
    ADMIN,
    _call_as,
    client,
    db,
    wiring,
)

CATALOG = [
    "ibmi-agent",
    "ibmi-knowledge-agent",
    "ibmi-security-agent",
    "ibmi-sysadmin-agent",
]


@pytest.fixture
def applied(monkeypatch: pytest.MonkeyPatch) -> dict[str, StoredAgent]:
    """The stored agents, by id."""
    import runtime.agents as agents_mod

    stored: dict[str, StoredAgent] = {}
    monkeypatch.setattr(
        agents_mod, "stored_agent", lambda agent_id, user_id=None: stored.get(agent_id)
    )
    return stored


@pytest.fixture
def catalog(callers: Callers) -> TestClient:
    app = FastAPI()
    app.include_router(catalog_router)
    return callers.client(app, ADAM)


def test_the_catalog_lists_the_four_built_in_agents(
    catalog: TestClient, applied: dict[str, StoredAgent]
) -> None:
    applied["ibmi-agent"] = StoredAgent(
        id="ibmi-agent", name="IBM i Assistant", version=1, config={},
        ixora={"managed_by": MANAGED_BY},
    )  # fmt: skip
    resp = catalog.get("/catalog")
    assert resp.status_code == 200, resp.text
    agents = resp.json()["agents"]
    assert [a["id"] for a in agents] == CATALOG
    by_id: dict[str, Any] = {a["id"]: a for a in agents}
    assert by_id["ibmi-agent"]["name"] == "IBM i Assistant"
    assert by_id["ibmi-agent"]["description"]
    assert by_id["ibmi-agent"]["sources"] == [{"name": "system", "type": "ibmi"}]
    assert by_id["ibmi-knowledge-agent"]["sources"] == []
    assert [a["id"] for a in agents if a["applied"]] == ["ibmi-agent"]


def test_a_catalog_agent_answers_its_files(catalog: TestClient) -> None:
    resp = catalog.get("/catalog/ibmi-agent")
    assert resp.status_code == 200, resp.text
    files = resp.json()["files"]
    assert set(files) == {"agent.yaml", "instructions.md"}
    assert (
        files["agent.yaml"] == (CATALOG_DIR / "ibmi-agent" / "agent.yaml").read_text()
    )
    resp = catalog.get("/catalog/nope")
    assert (resp.status_code, resp.json()["error_id"]) == (
        404,
        "catalog_agent_not_found",
    )


@pytest.mark.parametrize("route", ["/manifests:apply", "/manifests:diff"])
def test_only_an_admin_applies_a_catalog_id(
    client: TestClient,  # noqa: F811
    callers: Callers,
    route: str,
) -> None:
    body = load_bundle(CATALOG_DIR / "ibmi-agent")
    resp = client.post(route, json=body)
    assert (resp.status_code, resp.json()["error_id"]) == (403, "agent_id_reserved")
    assert "ixora agents apply --catalog ibmi-agent" in resp.json()["detail"]
    # Any manifest that takes a catalog id, not only the catalog's own.
    body["manifest"]["name"] = "Mine"
    assert client.post(route, json=body).json()["error_id"] == "agent_id_reserved"

    # An admin's diff goes on to compile (a minimal manifest: nothing to
    # resolve); its apply follows the same path past the refusal.
    _call_as(client, callers, ADMIN)
    minimal = {
        "manifest": {
            "apiVersion": "ixora/v3",
            "kind": "Agent",
            "id": "ibmi-knowledge-agent",
            "name": "Mine",
            "instructions": "Answer.",
        }
    }
    resp = client.post("/manifests:diff", json=minimal)
    assert resp.status_code == 200, resp.text
