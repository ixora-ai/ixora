"""The toolkits service against real Postgres and a real vault.

DNS is a table (``getaddrinfo`` replaced). What is pinned: header values are
sealed in the vault bound to the toolkit, the header, and the URL, and never
stored in the clear; a row moved to another URL outside ixora fails to
decrypt; a new URL needs every value again; removing a toolkit removes its
values; ownership, sharing, and the URL guard use the right principal; test
lists the server's tools through the stored filters (the MCP client faked).
"""

from __future__ import annotations

import os
import socket
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from mcp.types import Tool
from pydantic import SecretStr
from sqlalchemy import insert, select, text, update
from sqlalchemy.engine import Engine

import agno.tools.mcp.mcp as agno_mcp
from auth.principals import Principal
from db.tables import principals, toolkits, vault_audit, vault_secrets
from toolkits import ssrf
from toolkits.service import (
    HEADER_KIND,
    AdminRequired,
    HeadersRequired,
    InvalidToolkit,
    NotToolkitOwner,
    ToolkitNameTaken,
    ToolkitNotFound,
    ToolkitOwnerDisabled,
    ToolkitsService,
    ToolkitUnreachable,
)
from toolkits.ssrf import UrlRefused
from vault.errors import VaultError
from vault.keyring import KEY_BYTES, Keyring
from vault.service import Vault

TOKEN = f"canary-{uuid4().hex}"
URL = "https://mcp.acmedev.example.com/mcp"


@pytest.fixture(autouse=True)
def dns(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    table = {
        "mcp.acmedev.example.com": "93.184.216.34",
        "other.acmedev.example.com": "93.184.216.35",
        "internal.acmedev.example.com": "10.0.0.5",
    }
    real = socket.getaddrinfo

    def getaddrinfo(host: str, port: Any, *args: Any, **kwargs: Any) -> Any:
        if host not in table:  # the database, for one
            return real(host, port, *args, **kwargs)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (table[host], port))]

    monkeypatch.setattr(ssrf.socket, "getaddrinfo", getaddrinfo)
    return table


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
    from db import get_postgres_db

    # ``used_by`` reads agno's component tables, which AgentOS creates at boot.
    get_postgres_db()._create_all_tables()
    vault = Vault(Keyring((os.urandom(KEY_BYTES),)), bound_engine)
    return ToolkitsService(engine=bound_engine, vault=vault)


def _add(service: ToolkitsService, owner: Principal, **fields: Any) -> Any:
    values: dict[str, Any] = {
        "name": "github",
        "url": URL,
        "headers": {"Authorization": SecretStr(f"Bearer {TOKEN}")},
    }
    return service.add(owner, **(values | fields))


def _stored(service: ToolkitsService, name: str = "github") -> Any:
    toolkit_id = service.get(name).id
    assert toolkit_id is not None
    stored = service.by_id(toolkit_id)
    assert stored is not None
    return stored


def _secrets(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(vault_secrets).where(vault_secrets.c.kind == HEADER_KIND)
            )
        )


def test_add_seals_header_values_and_lists_web_first(
    service, people, bound_engine
) -> None:
    toolkit = _add(service, people["alice"], confirm=["create_issue"])

    assert toolkit.owner == "alice"
    assert toolkit.host == "mcp.acmedev.example.com"
    assert toolkit.tool_name_prefix == "github"  # the name, by default
    assert toolkit.header_names == ["Authorization"]
    assert toolkit.confirm == ["create_issue"]
    assert [t.name for t in service.list()] == ["web", "github"]

    [secret] = _secrets(bound_engine)
    assert secret.owner_id == people["alice"].id
    assert secret.name == f"{toolkit.id}/authorization"
    assert secret.bound == {
        "toolkit": str(toolkit.id),
        "header": "authorization",
        "url": URL,
    }
    assert TOKEN.encode() not in secret.ciphertext
    with bound_engine.connect() as conn:
        dumped = conn.execute(text("SELECT row_to_json(t)::text FROM ixora.toolkits t"))
        assert TOKEN not in dumped.scalar_one()


def test_reveal_rebuilds_the_bound_fields_and_audits(
    service, people, bound_engine
) -> None:
    _add(service, people["alice"])
    stored = _stored(service)

    values = service.reveal_headers(
        stored, actor=people["bob"], agent_id="triage", run_id="run-1"
    )
    assert values == {"Authorization": f"Bearer {TOKEN}"}
    with bound_engine.connect() as conn:
        audit = conn.execute(
            select(
                vault_audit.c.purpose,
                vault_audit.c.principal,
                vault_audit.c.agent_id,
                vault_audit.c.run_id,
                vault_audit.c.outcome,
            ).where(vault_audit.c.action == "reveal")
        ).all()
    # The owner's credential, revealed for whoever runs the agent.
    assert [tuple(r) for r in audit] == [(HEADER_KIND, "bob", "triage", "run-1", "ok")]


def test_a_url_edited_outside_ixora_fails_to_decrypt(
    service, people, bound_engine
) -> None:
    toolkit = _add(service, people["alice"])
    with bound_engine.begin() as conn:
        conn.execute(
            update(toolkits)
            .where(toolkits.c.id == toolkit.id)
            .values(url="https://other.acmedev.example.com/mcp")
        )
    with pytest.raises(VaultError, match="failed to decrypt"):
        service.reveal_headers(_stored(service), actor=people["alice"])


def test_a_new_url_needs_every_header_value_again(service, people) -> None:
    _add(
        service,
        people["alice"],
        headers={
            "Authorization": SecretStr(f"Bearer {TOKEN}"),
            "X-Org": SecretStr("acmedev"),
        },
    )
    new_url = "https://other.acmedev.example.com/mcp"
    with pytest.raises(HeadersRequired, match="Authorization, X-Org"):
        service.update(people["alice"], "github", changes={"url": new_url})
    with pytest.raises(HeadersRequired, match="X-Org"):
        service.update(
            people["alice"],
            "github",
            changes={"url": new_url},
            headers={"Authorization": SecretStr("Bearer rotated")},
        )

    updated = service.update(
        people["alice"],
        "github",
        changes={"url": new_url},
        headers={"Authorization": SecretStr("Bearer rotated")},
        remove_headers=["x-org"],
    )
    assert updated.url == new_url
    assert updated.header_names == ["Authorization"]
    assert service.reveal_headers(_stored(service), actor=None) == {
        "Authorization": "Bearer rotated"
    }


def test_update_changes_only_the_fields_given(service, people) -> None:
    _add(service, people["alice"], include_tools=["a", "b"], exclude_tools=["c"])
    updated = service.update(
        people["alice"],
        "github",
        changes={"include_tools": None, "tool_name_prefix": "", "timeout_seconds": 90},
    )
    assert updated.include_tools is None
    assert updated.exclude_tools == ["c"]
    assert updated.tool_name_prefix is None
    assert updated.timeout_seconds == 90
    # The header value was not touched.
    assert service.reveal_headers(_stored(service), actor=None) == {
        "Authorization": f"Bearer {TOKEN}"
    }
    with pytest.raises(InvalidToolkit, match="url cannot be null"):
        service.update(people["alice"], "github", changes={"url": None})


def test_remove_deletes_the_header_values(service, people, bound_engine) -> None:
    _add(service, people["alice"])
    service.remove(people["alice"], "github")

    assert [t.name for t in service.list()] == ["web"]
    assert _secrets(bound_engine) == []
    with pytest.raises(ToolkitNotFound):
        service.get("github")


def test_a_name_belongs_to_one_toolkit(service, people) -> None:
    _add(service, people["alice"])
    with pytest.raises(ToolkitNameTaken) as taken:
        _add(service, people["bob"], headers={})
    assert taken.value.owner == "alice"


def test_only_the_owner_or_an_admin_changes_it(service, people) -> None:
    _add(service, people["alice"])
    with pytest.raises(NotToolkitOwner, match="belongs to alice"):
        service.update(people["bob"], "github", changes={"timeout_seconds": 5})
    _add(service, people["admin"], name="ops", headers={})
    with pytest.raises(NotToolkitOwner) as refused:
        service.remove(people["bob"], "ops")
    assert str(refused.value) == (
        "Toolkit 'ops' belongs to admin; only its owner or an admin may remove it."
    )
    with pytest.raises(NotToolkitOwner):
        service.remove(people["bob"], "github")

    shared = service.update(people["admin"], "github", changes={"shared": True})
    assert shared.shared and shared.owner == "alice"  # the owner stays
    with pytest.raises(AdminRequired):
        service.update(people["alice"], "github", changes={"shared": True})
    service.remove(people["admin"], "github")


def test_private_urls_follow_the_owners_role(service, people, dns) -> None:
    internal = "https://internal.acmedev.example.com/mcp"
    with pytest.raises(UrlRefused, match="private address"):
        _add(service, people["alice"], url=internal)

    # An admin's own toolkit may; an admin cannot put one on a member's.
    assert _add(service, people["admin"], name="ops", url=internal, headers={})
    _add(service, people["alice"])
    with pytest.raises(UrlRefused, match="private address"):
        service.update(
            people["admin"],
            "github",
            changes={"url": internal},
            headers={"Authorization": SecretStr("x" * 8)},
        )


def test_is_admin_reads_the_current_role(service, people, bound_engine) -> None:
    ops = _add(
        service,
        people["admin"],
        name="ops",
        url="https://internal.acmedev.example.com/mcp",
        headers={},
    )
    assert service.is_admin("admin")
    assert not service.is_admin("alice")
    assert not service.is_admin("nobody")
    with bound_engine.begin() as conn:
        conn.execute(
            update(principals)
            .where(principals.c.name == "admin")
            .values(disabled_at=text("now()"))
        )
    assert not service.is_admin("admin")
    # A disabled admin's toolkit loses private addresses too.
    stored = service.by_id(ops.id)
    assert stored is not None and not stored.owner_is_admin


class FakeClient:
    """agno's fastmcp ``Client`` for one connection, recording what it was sent."""

    opened: list[FakeClient] = []
    tools = ("search_issues", "create_issue", "delete_repo")

    def __init__(self, params: dict[str, Any]) -> None:
        self.url = params["url"]
        self.headers = dict(params.get("headers") or {})
        self.closed = False

    async def __aenter__(self) -> FakeClient:
        FakeClient.opened.append(self)
        return self

    async def __aexit__(self, *exc: object) -> None:
        self.closed = True

    async def initialize(self) -> None:
        pass

    async def list_tools(self) -> list[Tool]:
        return [
            Tool(name=n, description=f"{n} tool", input_schema={"type": "object"})
            for n in self.tools
        ]

    async def call_tool(self, *args: Any, **kwargs: Any) -> Any:
        return SimpleNamespace(content=[], structured_content=None, is_error=False)


@pytest.fixture
def mcp_server(monkeypatch: pytest.MonkeyPatch) -> list[FakeClient]:
    FakeClient.opened = []
    monkeypatch.setattr(
        agno_mcp,
        "_build_fastmcp_client",
        lambda transport, params, *args, **kwargs: FakeClient(params),
    )
    return FakeClient.opened


async def test_test_lists_the_tools_through_the_stored_filters(
    service, people, mcp_server
) -> None:
    _add(
        service,
        people["alice"],
        include_tools=["search_issues", "create_issue", "close_issue"],
        exclude_tools=["delete_repo"],
        confirm=["create_issue"],
    )
    result = await service.test(people["alice"], "github")

    assert result.host == "mcp.acmedev.example.com"
    assert [(t.name, t.agent_name, t.confirm) for t in result.tools] == [
        ("search_issues", "github_search_issues", False),
        ("create_issue", "github_create_issue", True),
    ]
    assert result.missing == ["close_issue"]
    # Unfiltered (agno refuses a filter naming a missing tool), with the
    # owner's header value, to the stored URL, and closed.
    [client] = mcp_server
    assert client.url == URL
    assert client.headers == {"Authorization": f"Bearer {TOKEN}"}
    assert client.closed


async def test_test_needs_a_toolkit_the_caller_may_use(
    service, people, mcp_server
) -> None:
    _add(service, people["alice"])
    with pytest.raises(NotToolkitOwner, match="not shared"):
        await service.test(people["bob"], "github")
    assert mcp_server == []

    service.update(people["admin"], "github", changes={"shared": True})
    assert (await service.test(people["bob"], "github")).tools
    assert (await service.test(people["admin"], "github")).tools


async def test_test_checks_the_url_again(service, people, dns, mcp_server) -> None:
    _add(service, people["alice"])
    dns["mcp.acmedev.example.com"] = "10.0.0.5"  # rebound since it was added
    with pytest.raises(UrlRefused, match="private address"):
        await service.test(people["alice"], "github")
    assert mcp_server == []


async def test_a_disabled_owners_toolkit_is_not_revealed_or_tested(
    service, people, bound_engine, mcp_server
) -> None:
    _add(service, people["alice"])
    _add(service, people["alice"], name="plain", headers={})
    with bound_engine.begin() as conn:
        conn.execute(
            update(principals)
            .where(principals.c.name == "alice")
            .values(disabled_at=text("now()"))
        )

    for name in ("github", "plain"):
        with pytest.raises(ToolkitOwnerDisabled) as refused:
            await service.test(people["admin"], name)
        assert str(refused.value) == (
            f"Toolkit '{name}' belongs to alice, who is disabled; it does not run "
            "until alice is enabled again."
        )
    with pytest.raises(ToolkitOwnerDisabled):
        service.reveal_headers(_stored(service), actor=people["admin"])
    assert mcp_server == []
    with bound_engine.connect() as conn:
        reveals = conn.execute(
            select(vault_audit).where(vault_audit.c.purpose == HEADER_KIND)
        ).all()
    assert reveals == []


async def test_a_server_that_fails_is_unreachable(service, people, monkeypatch) -> None:
    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise ConnectionRefusedError("no")

    monkeypatch.setattr(agno_mcp, "_build_fastmcp_client", refuse)
    _add(service, people["alice"])
    with pytest.raises(ToolkitUnreachable, match="mcp.acmedev.example.com"):
        await service.test(people["alice"], "github")
