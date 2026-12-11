"""``GET /learnings/knowledge`` and the two promote routes: who may list which
namespace, and each refusal. :mod:`learning.promote` and the stored agents
are fakes; the SQL behind them is tested in
``tests/integration/test_learning_storage.py``."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from agno.os.authz import Authorization
from fastapi import FastAPI
from fastapi.testclient import TestClient

import runtime.agents
from app.errors import install_error_handlers
from auth.principals import Principal
from learning import promote
from learning.router import learnings_router
from tests.http.conftest import Callers
from tests.http.test_runtime_router import ADMIN, EVE

# A person whose role may run agent ``sales`` and nothing else.
RUNNER = Principal(uuid4(), "rita", "runner", False, credential_id=str(uuid4()))
MANAGED = {"ixora": {"managed_by": "manifest"}}

AGENTS = {
    "sales": {
        "learning": True,
        "metadata": MANAGED,
        "dependencies": {"learning": "own"},
    },
    "audit": {
        "learning": True,
        "metadata": MANAGED,
        "dependencies": {"learning": "isolated"},
    },
    "ibmi-agent": {"learning": True, "metadata": MANAGED, "dependencies": {}},
    "quiet": {"learning": None, "metadata": MANAGED},
}


@pytest.fixture
def listed(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []

    def list_knowledge(namespace: str, limit: int, page: int) -> Any:
        calls.append(namespace)
        return [{"content_id": "c1", "namespace": namespace}], 1

    def stored(agent_id: str, user_id: str | None = None) -> Any:
        config = AGENTS.get(agent_id)
        return None if config is None else SimpleNamespace(config=config)

    monkeypatch.setattr(promote, "list_knowledge", list_knowledge)
    monkeypatch.setattr(runtime.agents, "stored_agent", stored)
    monkeypatch.setattr(
        runtime.agents,
        "is_manifest_managed",
        lambda metadata: bool((metadata or {}).get("ixora")),
    )
    return calls


def _client(callers: Callers, roles: Authorization, principal: Principal) -> TestClient:
    roles.set_role_scopes(
        "role:runner", ["agents:sales:run", "learnings:read"], name="runner"
    )
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(learnings_router)
    return callers.client(app, principal)


def _error(resp: Any) -> tuple[int, str]:
    return resp.status_code, resp.json()["error_id"]


def test_anyone_lists_the_shared_namespace(
    callers: Callers, roles: Authorization, listed: list[str]
) -> None:
    resp = _client(callers, roles, EVE).get("/learnings/knowledge")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "data": [{"content_id": "c1", "namespace": "shared"}],
        "meta": {"page": 1, "limit": 20, "total": 1},
    }
    assert listed == ["shared"]


def test_a_member_lists_an_agent_they_may_run(
    callers: Callers, roles: Authorization, listed: list[str]
) -> None:
    client = _client(callers, roles, RUNNER)
    assert client.get("/learnings/knowledge?agent_id=sales").status_code == 200
    assert listed == ["agent:sales"]


@pytest.mark.parametrize(
    ("principal", "query", "namespace"),
    [
        pytest.param(EVE, "agent_id=ibmi-agent", "shared", id="a shared agent"),
        pytest.param(ADMIN, "agent_id=audit", "agent:audit", id="admin, isolated"),
        pytest.param(ADMIN, "namespace=agent:audit", "agent:audit", id="admin, ns"),
    ],
)
def test_the_namespace_each_caller_lists(
    callers: Callers,
    roles: Authorization,
    listed: list[str],
    principal: Principal,
    query: str,
    namespace: str,
) -> None:
    resp = _client(callers, roles, principal).get(f"/learnings/knowledge?{query}")
    assert resp.status_code == 200, resp.text
    assert listed == [namespace]


@pytest.mark.parametrize(
    ("principal", "query"),
    [
        pytest.param(RUNNER, "agent_id=audit", id="an agent they may not run"),
        pytest.param(EVE, "agent_id=audit", id="an isolated agent"),
        pytest.param(EVE, "agent_id=quiet", id="an agent that learns nothing"),
        pytest.param(EVE, "agent_id=nope", id="no such agent"),
        pytest.param(EVE, "namespace=agent:sales", id="a namespace by name"),
    ],
)
def test_what_a_member_may_not_list_is_not_found(
    callers: Callers,
    roles: Authorization,
    listed: list[str],
    principal: Principal,
    query: str,
) -> None:
    resp = _client(callers, roles, principal).get(f"/learnings/knowledge?{query}")
    assert _error(resp) == (404, "learning_not_found")
    assert listed == []


def test_namespace_and_agent_id_together_are_refused(
    callers: Callers, roles: Authorization, listed: list[str]
) -> None:
    resp = _client(callers, roles, ADMIN).get(
        "/learnings/knowledge?namespace=shared&agent_id=sales"
    )
    assert _error(resp) == (400, "invalid_request")


def test_only_an_admin_promotes(
    callers: Callers, roles: Authorization, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(promote, "promote_entity", lambda *a: pytest.fail("called"))
    monkeypatch.setattr(promote, "promote_knowledge", lambda *a: pytest.fail("called"))
    client = _client(callers, roles, EVE)
    resp = client.post("/learnings/entity_agent:sales_system_x:promote")
    assert _error(resp) == (403, "admin_required")
    resp = client.post("/learnings/knowledge/c1:promote")
    assert _error(resp) == (403, "admin_required")


def test_an_admin_promotes_an_entity(
    callers: Callers, roles: Authorization, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, bool]] = []

    def promote_entity(learning_id: str, replace: bool) -> dict[str, Any]:
        calls.append((learning_id, replace))
        return {"learning_id": "entity_shared_system_x", "namespace": "shared"}

    monkeypatch.setattr(promote, "promote_entity", promote_entity)
    client = _client(callers, roles, ADMIN)
    url = "/learnings/entity_agent:sales_system_x:promote"
    assert client.post(url).status_code == 200
    assert client.post(url, json={"replace": True}).status_code == 200
    assert calls == [
        ("entity_agent:sales_system_x", False),
        ("entity_agent:sales_system_x", True),
    ]


def test_an_admin_promotes_learned_knowledge(
    callers: Callers, roles: Authorization, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        promote,
        "promote_knowledge",
        lambda content_id: {"content_id": f"{content_id}-s", "namespace": "shared"},
    )
    resp = _client(callers, roles, ADMIN).post("/learnings/knowledge/c1:promote")
    assert resp.json() == {"content_id": "c1-s", "namespace": "shared"}


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (promote.LearningNotFound("x"), (404, "learning_not_found")),
        (promote.LearningAlreadyShared("x"), (400, "learning_already_shared")),
        (promote.LearningExists("x"), (409, "learning_exists")),
    ],
)
def test_promote_refusals(
    callers: Callers,
    roles: Authorization,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    expected: tuple[int, str],
) -> None:
    def refuse(*args: Any) -> Any:
        raise error

    monkeypatch.setattr(promote, "promote_entity", refuse)
    monkeypatch.setattr(promote, "promote_knowledge", refuse)
    client = _client(callers, roles, ADMIN)
    assert _error(client.post("/learnings/x:promote")) == expected
    if not isinstance(error, promote.LearningExists):
        assert _error(client.post("/learnings/knowledge/x:promote")) == expected
