"""``GET /toolbox/prebuilt`` and ``GET /toolbox/prebuilt/{type}``: the
prebuilt toolsets of the vendored Toolbox files, for any signed-in caller."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.errors import install_error_handlers
from tests.http.conftest import Callers
from tests.http.test_runtime_router import EVE
from toolbox.router import toolbox_router


def _client(callers: Callers) -> TestClient:
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(toolbox_router)
    return callers.client(app, EVE)


def test_the_list_names_every_type_and_its_toolsets(callers: Callers) -> None:
    types = {t["type"]: t for t in _client(callers).get("/toolbox/prebuilt").json()}
    assert {"postgres", "mysql", "sqlite"} <= types.keys()
    postgres = types["postgres"]
    assert postgres["default"] == "data"
    toolsets = {t["name"]: t["tools"] for t in postgres["toolsets"]}
    assert {"data", "monitor", "health", "all"} <= toolsets.keys()
    assert "execute_sql" in toolsets["data"]
    assert "tools" not in postgres


def test_one_type_adds_descriptions(callers: Callers) -> None:
    client = _client(callers)
    one = client.get("/toolbox/prebuilt/postgres")
    assert one.status_code == 200
    described = {t["name"]: t["description"] for t in one.json()["tools"]}
    assert described["execute_sql"]
    missing = client.get("/toolbox/prebuilt/nosuch")
    assert (missing.status_code, missing.json()["error_id"]) == (404, "type_not_found")
