"""A manifest agent compiled with ``tools.toolkits`` loads with them attached.

Round trip on real Postgres: add toolkits → compile a manifest that names them
→ store the component through agno's db layer (stamped with its applier, as
apply does) → load it the way AgentOS does (``get_agent_by_id`` →
``Agent.from_dict``). Loading never connects. Also covers the remove guard,
the loads that leave a toolkit out (a personal toolkit of anyone but the
applier, or of a disabled owner), and that the agent's id reaches the skip
log and the vault audit row. ``slack`` attaches as agno's ``SlackTools`` while
``SLACK_TOKEN`` is set, and is left out once it is not.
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
from agno.tools.slack import SlackTools
from pydantic import SecretStr
from sqlalchemy import delete, select, text, update
from sqlalchemy.engine import Engine

import app._agent_load  # noqa: F401  — installs the from_dict patch
import toolkits.runtime as runtime_mod
from app.manifest import Bundle, compile_bundle
from auth.principals import Principal
from config import settings
from db.tables import principals, toolkits, vault_audit
from toolkits.runtime import IxoraMCPTools
from toolkits.service import HEADER_KIND, SLACK_ID, ToolkitInUse, ToolkitsService
from vault.keyring import KEY_BYTES, Keyring
from vault.service import Vault
from tests.integration.conftest import add_principal


@pytest.fixture(autouse=True)
def dns(monkeypatch: pytest.MonkeyPatch) -> None:
    real = socket.getaddrinfo

    def getaddrinfo(host: str, port: Any, *args: Any, **kwargs: Any) -> Any:
        if not host.endswith(".acmedev.example.com"):
            return real(host, port, *args, **kwargs)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)


@pytest.fixture
def people(bound_engine: Engine) -> dict[str, Principal]:
    people = {
        "alice": Principal(uuid4(), "alice", "member", False),
        "bob": Principal(uuid4(), "bob", "member", False),
        "admin": Principal(uuid4(), "admin", "admin", True),
        "root": Principal(uuid4(), "root", "admin", True),
    }
    with bound_engine.begin() as conn:
        for p in people.values():
            add_principal(conn, p.id, p.name, p.role)
    return people


@pytest.fixture
def service(bound_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> ToolkitsService:
    """The service the load hook uses too, so a reveal goes to this vault."""
    vault = Vault(Keyring((os.urandom(KEY_BYTES),)), bound_engine)
    service = ToolkitsService(engine=bound_engine, vault=vault)
    monkeypatch.setattr(runtime_mod, "get_toolkits_service", lambda: service)
    return service


def _disable(engine: Engine, name: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            update(principals)
            .where(principals.c.name == name)
            .values(disabled_at=text("now()"))
        )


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


def _config(
    agent_id: str, refs: list[Any], applier: Principal, stamped: str | None = None
) -> dict[str, Any]:
    """Compiled as ``applier`` and stamped as applied by ``stamped`` (default
    the applier), as apply writes it."""
    manifest = {
        "apiVersion": "ixora/v3",
        "kind": "Agent",
        "id": agent_id,
        "name": agent_id.title(),
        "toolkits": refs,
    }
    config = compile_bundle(
        Bundle.model_validate({"manifest": manifest}), principal=applier
    ).config
    stamp = {**config["metadata"]["ixora"], "applied_by": stamped or applier.name}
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
    github_id = service.get(people["alice"], "github").id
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


def test_an_instance_toolkit_attaches_for_any_applier(
    service, people, agno_db, store, bound_engine
) -> None:
    service.add(
        people["root"],
        name="wiki",
        url="https://wiki.acmedev.example.com/mcp",
        scope="instance",
    )
    store("helper", _config("helper", ["wiki"], people["bob"]))
    [wiki] = _mcp(_load(agno_db, "helper"))
    assert wiki.name == "wiki"

    # It does not depend on who added it.
    _disable(bound_engine, "root")
    assert len(_mcp(_load(agno_db, "helper"))) == 1


def test_a_personal_toolkit_attaches_only_for_its_owners_config(
    service, people, agno_db, store, caplog
) -> None:
    service.add(people["alice"], name="github", url="https://mcp.acmedev.example.com/")
    store("mine", _config("mine", ["github"], people["alice"]))
    assert len(_mcp(_load(agno_db, "mine"))) == 1

    # The same marker in a version someone else applied: left out, and the
    # warning names the agent.
    store("theirs", _config("theirs", ["github"], people["alice"], stamped="admin"))
    with caplog.at_level("WARNING", logger="toolkits.runtime"):
        agent = _load(agno_db, "theirs")
    assert _mcp(agent) == []
    assert (
        "Agent 'theirs': toolkit 'github' is alice's personal toolkit and the "
        "config was applied by admin; skipped"
    ) in caplog.text


def test_the_audit_row_of_a_run_reveal_names_the_agent(
    service, people, agno_db, store, bound_engine
) -> None:
    service.add(
        people["alice"],
        name="github",
        url="https://mcp.acmedev.example.com/",
        headers={"Authorization": SecretStr("Bearer canary-token")},
    )
    store("triage", _config("triage", ["github"], people["alice"]))
    [github] = _mcp(_load(agno_db, "triage"))

    assert github._provide_headers() == {"Authorization": "Bearer canary-token"}
    with bound_engine.connect() as conn:
        rows = conn.execute(
            select(vault_audit.c.agent_id, vault_audit.c.run_id).where(
                vault_audit.c.purpose == HEADER_KIND
            )
        ).all()
    # agno connects (and so reveals) before a run context reaches the toolkit.
    assert [tuple(r) for r in rows] == [("triage", None)]


def test_a_queued_run_whose_submitter_is_gone_reveals_no_header(
    service, people, agno_db, store, bound_engine
) -> None:
    """agno's queue worker runs a background run outside any request, as its
    submitter. A submitter revoked or disabled since acts for no one: the
    header is not revealed, rather than revealed and audited to no one."""
    from agno.os.authz.provider import AuthorizationContext
    from agno.run.authorization import RunAuthorization, authorization_scope

    from runtime.resolve import SubmitterInactive

    service.add(
        people["alice"],
        name="github",
        url="https://mcp.acmedev.example.com/",
        headers={"Authorization": SecretStr("Bearer canary-token")},
    )
    store("triage", _config("triage", ["github"], people["alice"]))
    [github] = _mcp(_load(agno_db, "triage"))
    gone = RunAuthorization(
        None,  # type: ignore[arg-type]
        AuthorizationContext(principal_id="sa:revoked-ci"),
        enforce_tools=False,
    )

    with authorization_scope(lambda: gone), pytest.raises(SubmitterInactive):
        github._provide_headers()
    with bound_engine.connect() as conn:
        assert (
            conn.execute(
                select(vault_audit.c.id).where(vault_audit.c.purpose == HEADER_KIND)
            ).all()
            == []
        )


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

    _disable(bound_engine, "alice")
    with caplog.at_level("WARNING", logger="toolkits.runtime"):
        agent = _load(agno_db, "triage")
    assert _mcp(agent) == []
    assert "query_web" in [getattr(t, "name", None) for t in agent.tools]
    assert (
        "Agent 'triage': toolkit 'github' belongs to alice, who is disabled; skipped"
    ) in caplog.text


def test_slack_attaches_while_slack_token_is_set(
    service, people, agno_db, store, monkeypatch, caplog
) -> None:
    monkeypatch.setattr(settings.tools, "slack_token", SecretStr("xoxb-test-dummy"))
    refs = [
        {
            "name": "slack",
            "exclude_tools": ["upload_file", "download_file"],
            "confirm": ["send_message"],
        }
    ]
    store("notifier", _config("notifier", refs, people["bob"]))

    [slack] = [t for t in _load(agno_db, "notifier").tools if isinstance(t, SlackTools)]
    assert list(slack.functions) == [
        "send_message",
        "send_message_thread",
        "list_channels",
        "get_channel_history",
    ]
    assert slack.functions["send_message"].requires_confirmation is True
    assert service.used_by(SLACK_ID) == ["notifier"]

    # SLACK_TOKEN removed since the apply: the agent loads without it.
    monkeypatch.setattr(settings.tools, "slack_token", None)
    with caplog.at_level("WARNING", logger="toolkits.runtime"):
        agent = _load(agno_db, "notifier")
    assert not [t for t in agent.tools or [] if isinstance(t, SlackTools)]
    assert (
        "Agent 'notifier': toolkit 'slack' is not configured (SLACK_TOKEN is not "
        "set); skipped"
    ) in caplog.text


@pytest.mark.parametrize("marker", [None, "github", 7, {"id": "x"}])
def test_a_marker_that_is_not_a_list_breaks_no_toolkit_lookup(
    service, people, agno_db, store, marker
) -> None:
    """A stored config whose ``dependencies.toolkits`` is JSON null, a string,
    a number or an object must not make ``used_by`` fail for every toolkit (F28)."""
    service.add(people["alice"], name="github", url="https://mcp.acmedev.example.com/")
    config = _config("broken", ["github"], people["alice"])
    config["dependencies"] = {**config["dependencies"], "toolkits": marker}
    store("broken", config)
    github_id = service.get(people["alice"], "github").id
    assert service.used_by(github_id) == []
    assert service.used_by(SLACK_ID) == []
    service.remove(people["alice"], "github")


def test_an_unmanaged_marker_does_not_block_removal(
    service, people, agno_db, store
) -> None:
    """A member's own component that copies a toolkit id into an unstamped
    ``dependencies.toolkits`` never attaches it, so it does not hold the
    owner's removal back (F36)."""
    service.add(people["alice"], name="github", url="https://mcp.acmedev.example.com/")
    github_id = service.get(people["alice"], "github").id
    store(
        "squat",
        {"name": "Squat", "dependencies": {"toolkits": [{"id": str(github_id)}]}},
    )
    assert service.used_by(github_id) == []
    service.remove(people["alice"], "github")
