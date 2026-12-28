"""``/file-stores`` routes: what each caller sees and who may make a store
private, over HTTP in token mode (the ``callers`` fixture), with user
isolation on.

The stores are faked in memory; their database behaviour is covered in
``tests/integration/test_manifest_apply.py``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import runtime.agents as agents_mod
from auth.principals import Principal
from filesystems import stores
from filesystems.router import file_stores_router
from runtime.agents import StoredAgent
from tests.http.conftest import Callers

NOW = datetime(2026, 12, 4, tzinfo=UTC)
ALICE = Principal(uuid4(), "alice", "member", False, credential_id=str(uuid4()))
BOB = Principal(uuid4(), "bob", "member", False, credential_id=str(uuid4()))
ADMIN = Principal(uuid4(), "admin", "admin", True, credential_id=str(uuid4()))


def _agent(agent_id: str, owner: str, store: dict[str, Any]) -> StoredAgent:
    config = {"dependencies": {"filesystem": {"company": "none", "store": store}}}
    return StoredAgent(agent_id, agent_id, 1, config, {}, owner=owner)


SHARED = {"scope": "shared", "name": "acmedev-perf", "access": "read_write"}
AGENTS = [
    _agent("perf-watch", "alice", SHARED),
    _agent("perf-report", "alice", {**SHARED, "access": "read"}),
    _agent("bob-perf", "bob", SHARED),
    _agent("notes", "alice", {"scope": "agent", "access": "read_write"}),
]


@pytest.fixture
def store_rows(monkeypatch: pytest.MonkeyPatch) -> dict[str, stores.FileStore]:
    rows = {"acmedev-perf": stores.FileStore("acmedev-perf", "alice", False, NOW, NOW)}

    def set_private(name: str, private: bool, user_id: str | None) -> stores.FileStore:
        store = rows.get(name)
        if store is None:
            raise stores.StoreNotFound(f"No agent has been applied with {name!r}.")
        if user_id is not None and user_id != store.owner:
            raise stores.NotStoreOwner(f"{name!r} is owned by {store.owner}.")
        rows[name] = replace(store, private=private)
        return rows[name]

    monkeypatch.setattr(stores, "get", rows.get)
    monkeypatch.setattr(stores, "list_stores", lambda: list(rows.values()))
    monkeypatch.setattr(stores, "set_private", set_private)
    # Each caller sees its own agents; an admin (None) sees all.
    monkeypatch.setattr(
        agents_mod,
        "file_markers",
        lambda user_id: [
            (a.id, a.config) for a in AGENTS if user_id is None or a.owner == user_id
        ],
    )
    return rows


@pytest.fixture
def client_as(callers: Callers) -> Callable[..., TestClient]:
    def _client(principal: Principal, scopes: list[str] | None = None) -> TestClient:
        app = FastAPI()
        app.include_router(file_stores_router)
        return callers.client(app, principal, scopes)

    return _client


def test_a_member_lists_stores_with_the_agents_it_may_see(
    client_as: Callable[..., TestClient], store_rows: dict[str, stores.FileStore]
) -> None:
    response = client_as(ALICE).get("/file-stores")

    assert response.status_code == 200
    [store] = response.json()
    assert (store["name"], store["namespace"], store["owner"], store["private"]) == (
        "acmedev-perf",
        "shared/acmedev-perf",
        "alice",
        False,
    )
    assert store["agents"] == [
        {"id": "perf-watch", "access": "read_write"},
        {"id": "perf-report", "access": "read"},
    ]

    everyone = client_as(ADMIN).get("/file-stores/acmedev-perf").json()
    assert [a["id"] for a in everyone["agents"]] == [
        "perf-watch",
        "perf-report",
        "bob-perf",
    ]


def test_an_unknown_store_is_not_found(
    client_as: Callable[..., TestClient], store_rows: dict[str, stores.FileStore]
) -> None:
    for client, method in (
        (client_as(ALICE), "get"),
        (client_as(ALICE), "put"),
    ):
        kwargs = {"json": {"private": True}} if method == "put" else {}
        response = getattr(client, method)("/file-stores/missing", **kwargs)
        assert response.status_code == 404
        assert response.json()["error_id"] == "file_store_not_found"


@pytest.mark.parametrize("principal", [ALICE, ADMIN])
def test_the_owner_or_an_admin_makes_a_store_private_and_public(
    client_as: Callable[..., TestClient],
    store_rows: dict[str, stores.FileStore],
    principal: Principal,
) -> None:
    client = client_as(principal)

    private = client.put("/file-stores/acmedev-perf", json={"private": True})
    assert private.status_code == 200
    assert private.json()["private"] is True
    assert store_rows["acmedev-perf"].private is True

    public = client.put("/file-stores/acmedev-perf", json={"private": False})
    assert public.json()["private"] is False


def test_another_member_may_not_change_a_store(
    client_as: Callable[..., TestClient], store_rows: dict[str, stores.FileStore]
) -> None:
    response = client_as(BOB).put("/file-stores/acmedev-perf", json={"private": True})

    assert response.status_code == 403
    assert response.json()["error_id"] == "not_file_store_owner"
    assert store_rows["acmedev-perf"].private is False


def test_the_body_holds_only_private(
    client_as: Callable[..., TestClient], store_rows: dict[str, stores.FileStore]
) -> None:
    response = client_as(ALICE).put(
        "/file-stores/acmedev-perf", json={"private": True, "owner": "bob"}
    )

    assert response.status_code == 422


@pytest.mark.parametrize("principal", [ALICE, ADMIN])
@pytest.mark.parametrize("private", [True, False])
def test_the_notes_store_is_the_instances(
    client_as: Callable[..., TestClient],
    monkeypatch: pytest.MonkeyPatch,
    principal: Principal,
    private: bool,
) -> None:
    """Nobody, an admin included, makes the instance's notes store private or
    changes it; the real ``set_private`` refuses before it reads a row."""

    def no_read(name: str) -> None:
        raise AssertionError("the reserved store is refused before any read")

    monkeypatch.setattr(stores, "get", no_read)
    monkeypatch.setattr(
        agents_mod, "file_markers", lambda user_id: [(a.id, a.config) for a in AGENTS]
    )
    response = client_as(principal).put("/file-stores/notes", json={"private": private})

    assert response.status_code == 403
    assert response.json()["error_id"] == "file_store_reserved"
