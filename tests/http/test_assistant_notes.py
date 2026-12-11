"""Ixora Assistant's notes: one notebook per person (``app.company``).

- ``OSManager(notes=...)`` is a ``FileSystem`` with ``user_scoped=True`` in
  :data:`app.company.NOTES_NAMESPACE`, declared on ``AgentOS`` too, and Ixora
  Assistant's team holds the ``notes_`` tools.
- No manifest store can name that namespace, and agno's ``filesystem`` config
  key stays refused on stored agents.
- A member's chat writes and reads that member's notebook only.
- On agno's ``/filesystem`` routes a member lists and reads only their own
  notes, and is refused another person's; an admin reads every person's.
- A member reads Company's attention counts (``GET /company/attention/*``
  asks ``tasks:read``).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import uuid4

import pytest
from agno.db.sqlite import SqliteDb
from agno.fs import FileSystem
from agno.fs._paths import normalize_namespace
from agno.os import AgentOS
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.company import NOTES_NAMESPACE
from auth.principals import Principal
from filesystems.attach import namespace
from runtime.agents import REFUSED_CONFIG_KEYS
from tests.http.conftest import INTERNAL_TOKEN, Callers
from tests.http.test_company import _chat, _Scripted

DEVUSER = Principal(uuid4(), "devuser", "member", False, credential_id=str(uuid4()))
ALICE = Principal(uuid4(), "alice", "member", False, credential_id=str(uuid4()))
ADMIN = Principal(uuid4(), "admin", "admin", True, credential_id=str(uuid4()))


@pytest.fixture
def company(
    build: Callable[..., FastAPI],
    callers: Callers,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
) -> FastAPI:
    import db

    notes_db = SqliteDb(db_file=str(tmp_path / "notes.db"))
    monkeypatch.setattr(db, "get_postgres_db", lambda: notes_db)
    app = build(
        scheduler=True,
        scheduler_base_url="http://127.0.0.1:8000",
        company=True,
        durable_queue=True,
    )
    app.state.internal_service_token = INTERNAL_TOKEN
    return app


def _notes(app: FastAPI) -> FileSystem:
    agent_os: AgentOS = app.state.test_agent_os
    assert agent_os._manager is not None
    notes = agent_os._manager.config.notes
    assert isinstance(notes, FileSystem)
    return notes


def test_ixora_assistant_keeps_notes_per_person(company: FastAPI) -> None:
    agent_os: AgentOS = company.state.test_agent_os
    notes = _notes(company)

    assert notes.namespace == normalize_namespace(NOTES_NAMESPACE)
    assert notes.user_scoped is True
    assert not notes.read_only
    # The same store is declared on AgentOS, so /filesystem serves it.
    assert agent_os.filesystems == [notes]
    team = agent_os._manager.team  # type: ignore[union-attr]
    names = {
        name
        for toolkit in team.tools or []
        for name in getattr(toolkit, "functions", {}) or {}
    }
    assert {"notes_read_file", "notes_write_file", "notes_list_files"} <= names


@pytest.mark.parametrize("scope", ["agent", "user", "shared"])
@pytest.mark.parametrize(
    "name", ["assistant", "notes", "assistant/notes", "Assistant", "x"]
)
def test_no_manifest_store_reaches_the_notes_namespace(scope: str, name: str) -> None:
    """A manifest store is ``agent/<id>``, ``agent/<id>/{user_id}`` or
    ``shared/<name>``: never the notes namespace, nor one inside it."""
    notes = normalize_namespace(NOTES_NAMESPACE)
    store = normalize_namespace(namespace(scope, name, name))

    assert store != notes
    assert not store.startswith(notes + "/")
    assert not notes.startswith(store + "/")
    assert store.split("/", 1)[0] in ("agent", "shared")
    assert notes.split("/", 1)[0] not in ("agent", "shared", "company")


def test_a_stored_agent_cannot_declare_a_filesystem() -> None:
    assert "filesystem" in REFUSED_CONFIG_KEYS


def _files(client: TestClient, principal: Principal, callers: Callers) -> Any:
    response = client.get(
        "/filesystem/files",
        params={"namespace": normalize_namespace(NOTES_NAMESPACE)},
        headers=callers.headers(principal),
    )
    assert response.status_code == 200, response.text
    return {(f["path"], f.get("user_id")) for f in response.json()["entries"]}


def test_a_member_browses_only_their_own_notes(
    company: FastAPI, callers: Callers
) -> None:
    notes = _notes(company)
    notes.partition("devuser").write("ideas.md", "devuser's note")
    notes.partition("alice").write("plans.md", "alice's note")
    client = TestClient(company)

    assert {path for path, _ in _files(client, DEVUSER, callers)} == {"ideas.md"}
    assert {path for path, _ in _files(client, ALICE, callers)} == {"plans.md"}
    assert {path for path, _ in _files(client, ADMIN, callers)} == {
        "ideas.md",
        "plans.md",
    }

    listed = client.get("/filesystem/namespaces", headers=callers.headers(DEVUSER))
    assert listed.status_code == 200, listed.text
    ids = [
        entry["id"]
        for entry in listed.json()["namespaces"]
        if entry["namespace"] == normalize_namespace(NOTES_NAMESPACE)
    ]
    assert len(ids) == 1

    def read(principal: Principal, path: str, user_id: str | None = None) -> Any:
        params = {"filesystem_id": ids[0], "path": path}
        if user_id is not None:
            params["user_id"] = user_id
        return client.get(
            "/filesystem/content", params=params, headers=callers.headers(principal)
        )

    own = read(DEVUSER, "ideas.md")
    assert own.status_code == 200, own.text
    assert "devuser's note" in own.text
    # Another person's note: not in the member's own notebook, and naming
    # that person's partition is refused.
    assert read(DEVUSER, "plans.md").status_code == 404
    assert read(DEVUSER, "plans.md", user_id="alice").status_code == 403
    searched = client.get(
        "/filesystem/search",
        params={"filesystem_id": ids[0], "query": "note"},
        headers=callers.headers(DEVUSER),
    )
    assert searched.status_code == 200, searched.text
    assert "alice" not in searched.text
    # An admin reads any person's notebook.
    theirs = read(ADMIN, "plans.md", user_id="alice")
    assert theirs.status_code == 200, theirs.text
    assert "alice's note" in theirs.text


def test_a_members_chat_keeps_notes_in_their_own_notebook(
    company: FastAPI, callers: Callers
) -> None:
    agent_os: AgentOS = company.state.test_agent_os
    team = agent_os._manager.team  # type: ignore[union-attr]
    notes = _notes(company)

    team.model = _Scripted(
        [[("notes_write_file", {"path": "prefs.md", "content": "CSV please"})]]
    )
    _chat(company, callers.headers(DEVUSER))

    assert notes.partition("devuser").read("prefs.md") == "CSV please"
    assert notes.partition("alice").read("prefs.md") is None
    assert notes.partition(None).read("prefs.md") is None

    team.model = model = _Scripted([[("notes_read_file", {"path": "prefs.md"})]])
    _chat(company, callers.headers(ALICE))
    [(tool, result)] = model.results
    assert "CSV please" not in result, result


def test_a_member_reads_the_attention_counts(
    company: FastAPI, callers: Callers
) -> None:
    client = TestClient(company)
    for path in ("/company/attention/counts", "/company/attention/items"):
        response = client.get(path, headers=callers.headers(DEVUSER))
        assert response.status_code == 200, (path, response.text)
