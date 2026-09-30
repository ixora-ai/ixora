"""``app.factory.ixora_base_app``: ixora's routes travel with each AgentOS app.

``app.multi_main`` mounts one AgentOS per instance (``/full``) and the CLI
drives it through one base URL, so ``/full/connections`` must resolve next to
``/full/agents`` rather than only at the parent's root.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.factory import ixora_base_app


@pytest.fixture
def mounted() -> TestClient:
    parent = FastAPI()
    parent.mount("/full", ixora_base_app())
    return TestClient(parent)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/full/auth/me"),
        ("GET", "/full/connections"),
        ("POST", "/full/manifests:apply"),
        ("GET", "/full/agents/order-holds/runtime"),
        ("GET", "/full/agents:runtime"),
        ("PUT", "/full/agents/order-holds/bindings"),
        ("GET", "/full/secrets"),
    ],
)
def test_ixora_routes_resolve_under_the_mount(
    mounted: TestClient, method: str, path: str
) -> None:
    """No principal here, so a route that exists refuses with 401, not 404."""
    response = mounted.request(method, path, json={})
    assert response.status_code == 401
    assert response.json()["error_id"] == "authentication_required"


def test_the_parent_root_serves_none_of_them(mounted: TestClient) -> None:
    assert mounted.get("/connections").status_code == 404
