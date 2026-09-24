"""A manifest agent compiled with ``tools.toolkits`` loads with them attached.

Round trip on real Postgres: add toolkits → compile a manifest that names them
→ store the component through agno's db layer (stamped with its applier, as
apply does) → load it the way AgentOS does (``get_agent_by_id`` →
``Agent.from_dict``). Loading never connects. Also covers the remove guard and
the loads that leave a toolkit out.
"""

from __future__ import annotations

import os
import socket
from collections.abc import Iterator
from typing import Any
from uuid import uuid4

import pytest
from agno.agent.agent import get_agent_by_id
from agno.db.base import ComponentType
from pydantic import SecretStr
from sqlalchemy import delete, insert, text, update
from sqlalchemy.engine import Engine

import app._agent_load  # noqa: F401  — installs the from_dict patch
from app.manifest import Bundle, compile_bundle
from auth.principals import Principal
from db.tables import principals, toolkits
from toolkits import ssrf
from toolkits.runtime import IxoraMCPTools
from toolkits.service import ToolkitInUse, ToolkitsService
from vault.keyring import KEY_BYTES, Keyring
from vault.service import Vault


@pytest.fixture(autouse=True)
def dns(monkeypatch: pytest.MonkeyPatch) -> None:
    real = socket.getaddrinfo

    def getaddrinfo(host: str, port: Any, *args: Any, **kwargs: Any) -> Any:
        if not host.endswith(".acmedev.example.com"):
            return real(host, port, *args, **kwargs)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(ssrf.socket, "getaddrinfo", getaddrinfo)


@pytest.fixture
def people(bound_engine: Engine) -> dict[str, Principal]:
    people = {
        "alice": Principal(uuid4(), "alice", "member", False),
        "bob": Principal(uuid4(), "bob", "member", False),
        "admin": Principal(uuid4(), "admin", "admin", True),
    }
    with bound_engine.begin() as conn:
        for p in people.values():
            conn.execute(insert(principals).values(id=p.id, name=p.name, role=p.role))
    return people


@pytest.fixture
def service(bound_engine: Engine) -> ToolkitsService:
    vault = Vault(Keyring((os.urandom(KEY_BYTES),)), bound_engine)
    return ToolkitsService(engine=bound_engine, vault=vault)


@pytest.fixture
def agno_db(test_engine):  # type: ignore[no-untyped-def]
    from db import get_postgres_db

    return get_postgres_db()


@pytest.fixture
def store(agno_db) -> Iterator[Any]:  # type: ignore[no-untyped-def]
    """``store(agent_id, config)`` creates a published agent; removed afterwards."""
    ids: list[str] = []

    def _store(agent_id: str, config: dict[str, Any]) -> None:
        agno_db.create_component_with_config(
            component_id=agent_id,
            component_type=ComponentType.AGENT,
            name=config["name"],
            config=config,
            metadata=config.get("metadata"),
            stage="published",
        )
        ids.append(agent_id)

    yield _store
    for cid in ids:
        try:
            agno_db.delete_component(cid, hard_delete=True)
        except Exception:  # pragma: no cover — best-effort cleanup
            pass


def _config(agent_id: str, refs: list[Any], applier: Principal) -> dict[str, Any]:
    manifest = {
        "kind": "Agent",
        "id": agent_id,
        "name": agent_id.title(),
        "tools": {"toolkits": refs},
    }
    config = compile_bundle(
        Bundle.model_validate({"manifest": manifest}), principal=applier
    ).config
    stamp = {**config["metadata"]["ixora"], "applied_by": applier.name}
    return {**config, "metadata": {**config["metadata"], "ixora": stamp}}


def _load(agno_db: Any, agent_id: str) -> Any:
    from registry import create_registry

    agent = get_agent_by_id(agno_db, agent_id, registry=create_registry())
    assert agent is not None
    return agent


def _mcp(agent: Any) -> list[IxoraMCPTools]:
    return [t for t in agent.tools or [] if isinstance(t, IxoraMCPTools)]


def test_load_attaches_toolkits_with_the_effective_filters(
    service, people, agno_db, store
) -> None:
    service.add(
        people["alice"],
        name="github",
        url="https://mcp.acmedev.example.com/mcp",
        include_tools=["search_issues", "create_issue", "close_issue"],
        exclude_tools=["delete_repo"],
        confirm=["close_issue"],
        headers={"Authorization": SecretStr("Bearer canary-token")},
    )
    refs = [
        {
            "name": "github",
            "include_tools": ["search_issues", "create_issue"],
            "exclude_tools": ["search_issues"],
            "confirm": ["create_issue"],
        },
        "web",
    ]
    store("triage", _config("triage", refs, people["alice"]))

    agent = _load(agno_db, "triage")
    [github] = _mcp(agent)
    assert github.url == "https://mcp.acmedev.example.com/mcp"
    assert github.transport == "streamable-http"
    assert github.include_tools == ["search_issues", "create_issue"]
    assert github.exclude_tools == ["delete_repo", "search_issues"]
    assert github.requires_confirmation_tools == ["close_issue", "create_issue"]
    assert github.tool_name_prefix == "github"
    assert github.header_provider is not None
    assert not github.initialized  # loading never connects
    names = [getattr(t, "name", None) for t in agent.tools]
    assert "query_web" in names

    # The toolkit is in use: removing it is refused.
    github_id = service.get("github").id
    assert service.used_by(github_id) == ["triage"]
    with pytest.raises(ToolkitInUse, match="used by the current config of: triage"):
        service.remove(people["alice"], "github")


def test_an_agent_not_managed_by_a_manifest_gets_no_toolkits(
    service, people, agno_db, store
) -> None:
    service.add(people["alice"], name="github", url="https://mcp.acmedev.example.com/")
    config = _config("studio", ["github"], people["alice"])
    config["metadata"] = {}  # a Studio agent: no ixora stamp
    store("studio", config)
    assert _mcp(_load(agno_db, "studio")) == []


def test_an_unshared_toolkit_is_left_out_for_another_applier(
    service, people, agno_db, store
) -> None:
    service.add(
        people["admin"],
        name="wiki",
        url="https://wiki.acmedev.example.com/mcp",
        shared=True,
    )
    store("helper", _config("helper", ["wiki"], people["bob"]))
    assert len(_mcp(_load(agno_db, "helper"))) == 1

    service.update(people["admin"], "wiki", changes={"shared": False})
    assert _mcp(_load(agno_db, "helper")) == []


def test_a_removed_row_is_left_out_and_the_load_still_works(
    service, people, agno_db, store, bound_engine
) -> None:
    service.add(people["alice"], name="github", url="https://mcp.acmedev.example.com/")
    store("orphan", _config("orphan", ["github", "web"], people["alice"]))
    with bound_engine.begin() as conn:
        conn.execute(delete(toolkits).where(toolkits.c.name == "github"))

    agent = _load(agno_db, "orphan")
    assert _mcp(agent) == []
    assert "query_web" in [getattr(t, "name", None) for t in agent.tools]


def test_a_disabled_owners_toolkit_is_left_out(
    service, people, agno_db, store, bound_engine, caplog
) -> None:
    service.add(
        people["alice"],
        name="github",
        url="https://mcp.acmedev.example.com/",
        headers={"Authorization": SecretStr("Bearer canary-token")},
    )
    store("triage", _config("triage", ["github", "web"], people["alice"]))
    assert len(_mcp(_load(agno_db, "triage"))) == 1

    with bound_engine.begin() as conn:
        conn.execute(
            update(principals)
            .where(principals.c.name == "alice")
            .values(disabled_at=text("now()"))
        )
    with caplog.at_level("WARNING", logger="toolkits.runtime"):
        agent = _load(agno_db, "triage")
    assert _mcp(agent) == []
    assert "query_web" in [getattr(t, "name", None) for t in agent.tools]
    assert "toolkit 'github' belongs to alice, who is disabled; skipped" in caplog.text
