"""HTTP-tier tests for the agents builder router (``DELETE /agents/{id}`` and
the ``/toolsets`` catalog).

The agno ``db`` layer and ``forget_sources`` are mocked so these stay fast
and deterministic. Creating and updating agents is ``POST /manifests:apply`` —
see ``tests/http/test_manifest_router.py``.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import agents.tools.ibmi_studio_shared as shared_mod
import app.agents_builder_router as router_mod
import sources.service as sources_mod


@pytest.fixture
def tools_dir(tmp_path, monkeypatch):
    """Point the legacy on-disk USER_TOOLS_DIR at a temp dir."""
    monkeypatch.setattr(shared_mod, "USER_TOOLS_DIR", tmp_path)
    return tmp_path


@pytest.fixture(autouse=True)
def forgetting(monkeypatch) -> MagicMock:
    """What ``DELETE /agents/{id}`` forgets the agent's wiring and sources
    with (``forgetting.forget``)."""
    service = MagicMock()
    monkeypatch.setattr(sources_mod, "forget_sources", service.forget)
    return service


@pytest.fixture
def client(tools_dir) -> TestClient:
    app = FastAPI()
    app.include_router(router_mod.agents_builder_router)
    return TestClient(app)


def mock_db(
    monkeypatch,
    *,
    existing: dict[str, Any] | None = None,
    deleted: bool = True,
) -> MagicMock:
    db = MagicMock()
    db.id = "agentos-db"
    db.get_component.return_value = existing
    db.delete_component.return_value = deleted
    monkeypatch.setattr(router_mod, "get_postgres_db", lambda *a, **k: db)
    return db


# --------------------------------------------------------------------------
# delete
# --------------------------------------------------------------------------


def test_delete_existing_204(client, monkeypatch, forgetting):
    db = mock_db(monkeypatch, existing={"component_id": "foo"}, deleted=True)
    resp = client.delete("/agents/foo")
    assert resp.status_code == 204
    # Archive (agno 3.0 semantics), never hard delete: the archived row is what
    # lets agno refuse to re-enable the schedules the cascade disabled (#254).
    db.delete_component.assert_called_once_with("foo", user_id=None)
    # Its wiring goes, so the connections it held can be removed.
    forgetting.forget.assert_called_once_with("foo")


def test_delete_pinned_by_live_team_409(client, monkeypatch, forgetting):
    from agno.db.base import ComponentDependencyError

    db = mock_db(monkeypatch, existing={"component_id": "foo"})
    db.delete_component.side_effect = ComponentDependencyError(
        "Cannot delete foo: referenced by ops-team"
    )
    resp = client.delete("/agents/foo")
    assert resp.status_code == 409
    assert "referenced by ops-team" in resp.json()["detail"]
    forgetting.forget.assert_not_called()


def test_delete_absent_404(client, monkeypatch):
    mock_db(monkeypatch, deleted=False)
    resp = client.delete("/agents/ghost")
    assert resp.status_code == 404
    assert "not found" in resp.json()["detail"]


def test_delete_looks_up_agents_only(client, monkeypatch, forgetting):
    """F42: a team or workflow id is 404 here; agents:delete archives agents
    only. The type filter is agno's, so the lookup must carry it."""
    from agno.db.base import ComponentType

    db = mock_db(monkeypatch, existing=None)
    resp = client.delete("/agents/ops-team")
    assert resp.status_code == 404
    assert "not found" in resp.json()["detail"]
    assert db.get_component.call_args.kwargs["component_type"] is ComponentType.AGENT
    db.delete_component.assert_not_called()


def test_delete_keeps_legacy_tool_scope_dir(client, monkeypatch, tools_dir):
    # Archive is reversible: a restored legacy agent must still find its
    # on-disk tools. The id stays reserved, so no other agent can inherit them.
    mock_db(monkeypatch, existing={"component_id": "foo"}, deleted=True)
    tool_dir = tools_dir / "foo"
    tool_dir.mkdir()
    (tool_dir / "tools.yaml").write_text("tools: {}\n")

    resp = client.delete("/agents/foo")
    assert resp.status_code == 204
    assert (tool_dir / "tools.yaml").exists()


@pytest.fixture
def as_caller(tools_dir):
    """A client whose requests carry agno's auth state for ``user_id``: a
    member under user isolation, or an admin."""

    def build(user_id: str, *, admin: bool = False) -> TestClient:
        app = FastAPI()

        @app.middleware("http")
        async def auth_state(request, call_next):
            request.state.user_id = user_id
            request.state.scopes = ["agent_os:admin"] if admin else ["agents:delete"]
            request.state.admin_scope = "agent_os:admin"
            request.state.user_isolation_enabled = True
            return await call_next(request)

        app.include_router(router_mod.agents_builder_router)
        return TestClient(app)

    return build


def test_a_member_archives_their_own_agent(as_caller, monkeypatch, forgetting):
    db = mock_db(monkeypatch, existing={"component_id": "foo", "user_id": "bob"})

    assert as_caller("bob").delete("/agents/foo").status_code == 204
    # F41: scoped as agno's own delete route, so only bob's parents veto.
    db.delete_component.assert_called_once_with("foo", user_id="bob")


def test_a_members_409_redacts_ids_they_may_not_see(as_caller, monkeypatch, forgetting):
    """F41: the 409 names only the parents the caller may see, as agno's
    DELETE /components/{id} does (its _conflict_detail)."""
    from agno.db.base import ComponentDependencyError

    db = mock_db(monkeypatch)
    visible = {"foo": {"component_id": "foo", "user_id": "bob"}, "bob-team": {}}
    db.get_component.side_effect = lambda cid, **kw: visible.get(cid)
    db.get_dependents.return_value = [
        {"parent_component_id": "bob-team"},
        {"parent_component_id": "eve-secret-team"},
    ]
    db.get_links.return_value = []
    db.delete_component.side_effect = ComponentDependencyError(
        "Cannot delete foo: referenced by bob-team, eve-secret-team"
    )

    resp = as_caller("bob").delete("/agents/foo")

    assert resp.status_code == 409
    assert resp.json()["detail"] == (
        "Cannot delete foo: referenced by bob-team, another component"
    )
    forgetting.forget.assert_not_called()


@pytest.mark.parametrize(
    ("owner", "detail"),
    [
        ("eve", "foo is owned by eve: only its owner or an admin may change it"),
        (None, "foo is shared (it has no owner): only an admin may change it"),
    ],
)
def test_a_member_cannot_archive_anothers_or_a_shared_agent(
    as_caller, monkeypatch, forgetting, owner, detail
):
    db = mock_db(monkeypatch, existing={"component_id": "foo", "user_id": owner})

    resp = as_caller("bob").delete("/agents/foo")

    assert resp.status_code == 403
    assert resp.json()["detail"] == detail
    db.delete_component.assert_not_called()
    forgetting.forget.assert_not_called()


def test_an_admin_archives_anyones_agent(as_caller, monkeypatch, forgetting):
    db = mock_db(monkeypatch, existing={"component_id": "foo", "user_id": "eve"})

    assert as_caller("admin", admin=True).delete("/agents/foo").status_code == 204
    db.delete_component.assert_called_once_with("foo", user_id=None)


@pytest.mark.parametrize(
    ("user_id", "admin", "status"),
    [
        ("devuser", False, 204),
        ("admin", True, 204),
        ("devuser2", False, 404),
        # devuser's own account: the draft is devuser's, not sa:member-sa's.
        ("sa:member-sa", False, 404),
    ],
)
def test_another_callers_draft_is_not_found(
    as_caller, monkeypatch, forgetting, user_id, admin, status
):
    """The agent is read as agno's routes read it: another caller's draft is
    404, as an unknown id is, not a 403 that says it exists."""
    db = mock_db(monkeypatch)

    def get_component(component_id, component_type=None, user_id=None):
        # agno's catalog rule for a draft: its owner, or an unscoped caller.
        draft = {"component_id": component_id, "user_id": "devuser"}
        return draft if user_id in (None, "devuser") else None

    db.get_component.side_effect = get_component

    resp = as_caller(user_id, admin=admin).delete("/agents/foo")

    assert resp.status_code == status, resp.text
    if status == 404:
        assert resp.json()["detail"] == "Agent 'foo' not found"
        db.delete_component.assert_not_called()
        forgetting.forget.assert_not_called()


def test_apply_route_is_gone(client):
    resp = client.post("/agents:apply", json={"name": "x"})
    assert resp.status_code in (404, 405)


# --------------------------------------------------------------------------
# toolsets catalog (read-only; no db)
# --------------------------------------------------------------------------


def test_list_toolsets_returns_catalog(client):
    from agents.utils.tools import list_toolsets

    resp = client.get("/toolsets")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # The reserved toolsets come first, then every YAML toolset.
    assert [item["name"] for item in body] == ["sql", "discovery", "cl"] + list(
        list_toolsets()
    )
    # Curated metadata projection — no raw entry internals leak.
    for item in body:
        assert set(item) == {"name", "title", "description", "tool_count"}


def test_a_reserved_toolset_lists_its_built_in_tools(client):
    body = client.get("/toolsets/discovery").json()
    assert body["tools"] == ["list_schemas", "list_tables", "list_columns", "describe"]
    assert body["source"] == "builtin" and body["title"]
    assert all(body["tool_metadata"][t]["description"] for t in body["tools"])
    assert client.get("/toolsets/cl").json()["tools"] == ["run_cl"]


def test_get_toolset_returns_raw_entry(client):
    resp = client.get("/toolsets/daily_health")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # Raw passthrough: the toolsets.json entry exactly as stored.
    assert isinstance(body["tools"], list) and body["tools"]
    assert "source" in body
    assert "tool_metadata" in body
    assert body["title"]
    # Raw entry is NOT enriched with the metadata-only tool_count field.
    assert "tool_count" not in body


def test_get_toolset_unknown_404(client):
    resp = client.get("/toolsets/__nope__")
    assert resp.status_code == 404
    detail = resp.json()["detail"]
    assert detail == "Toolset '__nope__' not found"
    assert "[" not in detail  # no Python list repr


def test_get_toolset_shows_each_tools_sql(client):
    """Choosing a toolset over a custom tool rests on its SQL."""
    import yaml

    from agents.config import PROJECT_TOOLS_DIR
    from agents.utils.tools import CATALOG, list_toolsets

    before = client.get("/toolsets").json()
    body = client.get("/toolsets/performance").json()
    source = yaml.safe_load((PROJECT_TOOLS_DIR / body["source"]).read_text())
    for tool in body["tools"]:
        assert (
            body["tool_metadata"][tool]["statement"]
            == (source["tools"][tool]["statement"])
        )
    # A tool the runtime cannot resolve keeps its metadata, without SQL:
    # service_discovery lists list_service_categories, which only sys-admin.yaml
    # defines, and the runtime looks it up in service-discovery.yaml.
    discovery = client.get("/toolsets/service_discovery").json()
    categories = discovery["tool_metadata"]["list_service_categories"]
    assert "statement" not in categories and categories["description"]

    # The shared catalog is never changed.
    assert client.get("/toolsets/performance").json() == body
    assert client.get("/toolsets").json() == before
    assert len(before) == len(list_toolsets()) + 3  # and the reserved three
    assert all(
        "statement" not in meta
        for meta in CATALOG.raw("performance")["tool_metadata"].values()
    )
