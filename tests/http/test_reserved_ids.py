"""The ids the built-in IBM i team depends on (``runtime.agents.BUILTIN_IDS``):
only an admin applies or diffs a manifest that takes one (403
``agent_id_reserved``)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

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

EXAMPLES_DIR = Path(__file__).resolve().parents[2] / "examples" / "ibmi-agents"


@pytest.mark.parametrize("route", ["/manifests:apply", "/manifests:diff"])
def test_only_an_admin_applies_a_reserved_id(
    client: TestClient,  # noqa: F811
    callers: Callers,
    route: str,
) -> None:
    body = load_bundle(EXAMPLES_DIR / "ibmi-agent")
    resp = client.post(route, json=body)
    assert (resp.status_code, resp.json()["error_id"]) == (403, "agent_id_reserved")
    assert "reserved for the built-in IBM i team" in resp.json()["detail"]
    # Any manifest that takes a reserved id, not only the example's own.
    body["manifest"]["name"] = "Mine"
    assert client.post(route, json=body).json()["error_id"] == "agent_id_reserved"
