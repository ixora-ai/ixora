"""The toolkits service against real Postgres and a real vault.

DNS is a table (``getaddrinfo`` replaced). What is pinned: header values are
sealed in the vault bound to the toolkit, the header, and the URL, and never
stored in the clear; a row moved to another URL outside ixora fails to
decrypt; a new URL needs every value again; removing a toolkit removes its
values; names are unique per scope and resolve personal → instance → web for
each caller; who writes which scope; the URL guard and the disabled-owner rule
use the right principal; test lists the server's tools through the stored
filters (the MCP client faked).
"""

from __future__ import annotations

import asyncio
import os
import socket
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import agno.tools.mcp.mcp as agno_mcp
import pytest
from mcp.types import Tool
from pydantic import SecretStr
from sqlalchemy import select, text, update
from sqlalchemy.engine import Engine

from app._pin_toolkit_connect import PIN
from auth.principals import LOCAL_PRINCIPAL, Principal, PrincipalService
from auth.roles import role_slug, role_store
from config import settings
from db.tables import principals, toolkits, vault_audit, vault_secrets
from toolkits import service as toolkits_service
from toolkits.service import (
    HEADER_KIND,
    MAX_HEADER_VALUE,
    MAX_HEADERS,
    AdminRequired,
    HeadersRequired,
    InvalidToolkit,
    MemberToolkitsDisabled,
    NotToolkitOwner,
    ToolkitNameReserved,
    ToolkitNameTaken,
    ToolkitNotConfigured,
    ToolkitNotFound,
    ToolkitOwnerDisabled,
    ToolkitsService,
    ToolkitUnreachable,
)
from toolkits.ssrf import UrlRefused
from vault.errors import VaultError
from vault.keyring import KEY_BYTES, Keyring
from vault.service import Vault
from tests.fixtures.dns import DEADLINE, silent_dns
from tests.integration.conftest import add_principal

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

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    return table


@pytest.fixture
def people(bound_engine: Engine) -> dict[str, Principal]:
    people = {
        "alice": Principal(uuid4(), "alice", "member", False),
        "bob": Principal(uuid4(), "bob", "member", False),
        "carol": Principal(uuid4(), "carol", "member", False),
        "admin": Principal(uuid4(), "admin", "admin", True),
        "root": Principal(uuid4(), "root", "admin", True),
    }
    with bound_engine.begin() as conn:
        for p in people.values():
            add_principal(conn, p.id, p.name, p.role)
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
    """The only stored toolkit named ``name``."""
    with service._db().connect() as conn:
        [toolkit_id] = conn.execute(
            select(toolkits.c.id).where(toolkits.c.name == name)
        ).scalars()
    stored = service.by_id(toolkit_id)
    assert stored is not None
    return stored


def _disable(engine: Engine, name: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            update(principals)
            .where(principals.c.name == name)
            .values(disabled_at=text("now()"))
        )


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

    assert (toolkit.scope, toolkit.owner, toolkit.added_by) == (
        "personal",
        "alice",
        None,
    )
    assert toolkit.host == "mcp.acmedev.example.com"
    assert toolkit.tool_name_prefix == "github"  # the name, by default
    assert toolkit.header_names == ["Authorization"]
    assert toolkit.confirm == ["create_issue"]
    assert [t.name for t in service.list(people["alice"])] == ["web", "github"]
    # Only its owner and admins read a personal toolkit at all.
    assert [t.name for t in service.list(people["bob"])] == ["web"]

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

    assert [t.name for t in service.list(people["alice"])] == ["web"]
    assert _secrets(bound_engine) == []
    with pytest.raises(ToolkitNotFound):
        service.get(people["alice"], "github")


def test_names_are_unique_per_scope_and_resolve_for_each_caller(
    service, people
) -> None:
    alice, bob, carol, admin = (people[n] for n in ("alice", "bob", "carol", "admin"))
    _add(service, alice)
    with pytest.raises(ToolkitNameTaken) as taken:
        _add(service, alice, headers={})
    assert str(taken.value) == (
        "Toolkit 'github' (personal: alice) already exists; choose another name."
    )
    _add(service, bob, headers={})
    _add(service, admin, scope="instance", headers={})
    with pytest.raises(ToolkitNameTaken) as taken:
        _add(service, people["root"], scope="instance", headers={})
    assert (str(taken.value), taken.value.owner) == (
        "Toolkit 'github' (instance) already exists; choose another name.",
        None,
    )

    def resolved(principal: Principal, **kwargs: Any) -> tuple:
        toolkit = service.get(principal, "github", **kwargs)
        return toolkit.scope, toolkit.owner, toolkit.added_by

    assert resolved(alice) == ("personal", "alice", None)
    assert resolved(bob) == ("personal", "bob", None)
    assert resolved(carol) == ("instance", None, "admin")
    assert resolved(admin) == ("instance", None, "admin")
    assert resolved(alice, scope="instance") == ("instance", None, "admin")
    assert resolved(admin, owner="bob") == ("personal", "bob", None)
    assert service.get(carol, "web").builtin
    with pytest.raises(ToolkitNotFound, match=r"'github' \(personal: carol\)"):
        service.get(carol, "github", scope="personal")
    with pytest.raises(AdminRequired):
        service.get(alice, "github", owner="bob")

    def listed(principal: Principal, **kwargs: Any) -> list[tuple]:
        return [(t.name, t.scope, t.owner) for t in service.list(principal, **kwargs)]

    assert listed(alice) == [
        ("web", "builtin", None),
        ("github", "personal", "alice"),
        ("github", "instance", None),
    ]
    assert listed(carol) == [("web", "builtin", None), ("github", "instance", None)]
    assert listed(admin, everyone=True) == [
        ("web", "builtin", None),
        ("github", "personal", "alice"),
        ("github", "personal", "bob"),
        ("github", "instance", None),
    ]
    assert listed(admin, owner="bob") == [("github", "personal", "bob")]
    assert listed(alice, scope="instance") == [("github", "instance", None)]
    with pytest.raises(AdminRequired):
        service.list(alice, everyone=True)


def test_slack_exists_only_while_slack_token_is_set(
    service, people, monkeypatch
) -> None:
    alice = people["alice"]
    _add(service, alice)

    def listed(**kwargs: Any) -> list[tuple]:
        return [(t.name, t.scope) for t in service.list(alice, **kwargs)]

    assert listed() == [("web", "builtin"), ("github", "personal")]
    with pytest.raises(ToolkitNotConfigured, match="SLACK_TOKEN"):
        service.get(alice, "slack")

    monkeypatch.setattr(settings.tools, "slack_token", SecretStr("xoxb-test-dummy"))
    assert listed() == [
        ("web", "builtin"),
        ("slack", "builtin"),
        ("github", "personal"),
    ]
    assert listed(scope="builtin") == [("web", "builtin"), ("slack", "builtin")]
    assert listed(scope="personal") == [("github", "personal")]
    slack = service.get(alice, "slack")
    assert (slack.scope, slack.builtin, slack.host) == ("builtin", True, "slack.com")
    # No other scope holds the name.
    with pytest.raises(ToolkitNotFound):
        service.get(alice, "slack", scope="personal")
    with pytest.raises(ToolkitNameReserved):
        _add(service, people["admin"], name="slack", scope="instance", headers={})


def test_who_writes_which_scope(service, people) -> None:
    alice, bob, admin = people["alice"], people["bob"], people["admin"]
    _add(service, alice)

    # Another member never sees alice's toolkit: 404, not 403.
    with pytest.raises(ToolkitNotFound):
        service.update(bob, "github", changes={"timeout_seconds": 5})
    with pytest.raises(ToolkitNotFound):
        service.remove(bob, "github")
    # An admin may remove it but not change it.
    with pytest.raises(NotToolkitOwner) as refused:
        service.update(admin, "github", owner="alice", changes={"timeout_seconds": 5})
    assert str(refused.value) == (
        "Toolkit 'github' (personal: alice) — only its owner can change it."
    )
    assert service.update(alice, "github", changes={"timeout_seconds": 5})

    # Instance toolkits: admins add, change, and remove them; the adder stays.
    with pytest.raises(AdminRequired, match="Only an admin may add an instance"):
        _add(service, alice, name="ops", scope="instance", headers={})
    _add(service, admin, name="ops", scope="instance", headers={})
    with pytest.raises(AdminRequired) as refused_admin:
        service.update(alice, "ops", changes={"timeout_seconds": 5})
    assert str(refused_admin.value) == (
        "Toolkit 'ops' (instance) — only an admin can change it."
    )
    with pytest.raises(AdminRequired):
        service.remove(bob, "ops")
    changed = service.update(people["root"], "ops", changes={"timeout_seconds": 9})
    assert (changed.timeout_seconds, changed.added_by) == (9, "admin")
    service.remove(people["root"], "ops")

    service.remove(admin, "github", owner="alice")
    assert [t.name for t in service.list(alice)] == ["web"]


def test_member_toolkits_off_blocks_members_adding_personal_ones(
    service, people, monkeypatch
) -> None:
    _add(service, people["alice"])
    _add(service, people["admin"], name="ops", scope="instance", headers={})
    monkeypatch.setattr(settings.features, "member_toolkits", False)

    with pytest.raises(MemberToolkitsDisabled):
        _add(service, people["bob"], headers={})
    # Admins still add both; existing toolkits stay usable and writable.
    assert _add(service, people["admin"], headers={}).scope == "personal"
    assert service.update(people["alice"], "github", changes={"timeout_seconds": 5})
    assert service.get(people["bob"], "ops").scope == "instance"


def test_private_urls_follow_the_scope_and_the_owners_role(
    service, people, dns
) -> None:
    internal = "https://internal.acmedev.example.com/mcp"
    with pytest.raises(UrlRefused, match="private address"):
        _add(service, people["alice"], url=internal)

    # An admin's own toolkit may, and so may an instance toolkit.
    assert _add(service, people["admin"], name="ops", url=internal, headers={})
    assert _add(
        service,
        people["admin"],
        name="wiki",
        scope="instance",
        url=internal,
        headers={},
    )
    # The toolkit decides, not the caller: alice cannot move hers inside.
    _add(service, people["alice"])
    with pytest.raises(UrlRefused, match="private address"):
        service.update(
            people["alice"],
            "github",
            changes={"url": internal},
            headers={"Authorization": SecretStr("x" * 8)},
        )


async def test_a_member_scoped_token_of_an_admin_gets_no_private_reach(
    service, people, mcp_server
) -> None:
    """An admin's service account with the member role acts as the admin
    without ``agent_os:admin``: add refuses it a private URL, and so do
    update and test of the admin's personal toolkit (F32)."""
    admin = people["admin"]
    token = Principal(admin.id, admin.name, "member", False, via="sa:bot")
    internal = "https://internal.acmedev.example.com/mcp"
    _add(service, token, headers={})
    with pytest.raises(UrlRefused, match="private address"):
        service.update(token, "github", changes={"url": internal})
    with pytest.raises(UrlRefused, match="https is required"):
        service.update(
            token, "github", changes={"url": "http://mcp.acmedev.example.com/mcp"}
        )

    # The admin's own credential may; the token still cannot test it.
    service.update(admin, "github", changes={"url": internal})
    with pytest.raises(UrlRefused, match="private address"):
        await service.test(token, "github")
    assert mcp_server == []
    assert (await service.test(admin, "github")).tools
    # The admin's own test may reach the private address: not held (F35).
    assert [client.pinned_for for client in mcp_server] == [None]


def test_private_addresses_follow_the_owners_current_role(
    service, people, bound_engine
) -> None:
    internal = "https://internal.acmedev.example.com/mcp"
    ops = _add(service, people["admin"], name="ops", url=internal, headers={})
    wiki = _add(
        service,
        people["admin"],
        name="wiki",
        scope="instance",
        url=internal,
        headers={},
    )
    _disable(bound_engine, "admin")
    # A disabled admin's personal toolkit loses private addresses; an instance
    # toolkit does not depend on who added it.
    stored = service.by_id(ops.id)
    assert stored is not None and not stored.allow_private and stored.suspended
    shared = service.by_id(wiki.id)
    assert shared is not None and shared.allow_private and not shared.suspended


def test_private_addresses_read_the_owners_role_from_the_role_store(
    service, people, bound_engine, dns
) -> None:
    """``local`` (IXORA_AUTH=none) holds no role in agno's store and still owns
    toolkits as an admin; a demotion in the store takes effect at once."""
    internal = "https://internal.acmedev.example.com/mcp"
    PrincipalService(bound_engine).ensure_local_principal()
    mine = _add(service, LOCAL_PRINCIPAL, name="local_ops", url=internal, headers={})
    ops = _add(service, people["admin"], name="ops", url=internal, headers={})

    local = service.by_id(mine.id)
    assert local is not None and local.allow_private

    role_store().set_role("admin", role_slug("member"))
    demoted = service.by_id(ops.id)
    assert demoted is not None and not demoted.allow_private


class FakeClient:
    """agno's fastmcp ``Client`` for one connection, recording what it was sent."""

    opened: list[FakeClient] = []
    tools = ("search_issues", "create_issue", "delete_repo")

    def __init__(self, params: dict[str, Any]) -> None:
        self.url = params["url"]
        self.headers = dict(params.get("headers") or {})
        self.pinned_for = params.get(PIN)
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
    # held to the address its connect checks, as alice's lookups (F35)
    assert client.pinned_for == "alice"


async def test_test_of_a_toolkit_whose_dns_turned_silent_is_refused_at_the_deadline(
    service, people, monkeypatch
) -> None:
    # The check runs on asyncio's default executor, which run guards and other
    # lookups share: a silent DNS must not hold its thread.
    _add(service, people["alice"])
    with silent_dns(monkeypatch, "mcp.acmedev.example.com"):
        with pytest.raises(UrlRefused) as refused:
            await asyncio.wait_for(service.test(people["alice"], "github"), 2)

    assert str(refused.value) == (
        f"mcp.acmedev.example.com did not resolve within {DEADLINE:g} seconds"
    )


async def test_test_needs_a_toolkit_the_caller_may_use(
    service, people, mcp_server
) -> None:
    _add(service, people["alice"])
    with pytest.raises(ToolkitNotFound):
        await service.test(people["bob"], "github")
    # Admins no longer use another person's personal toolkit.
    with pytest.raises(NotToolkitOwner) as refused:
        await service.test(people["admin"], "github", owner="alice")
    assert str(refused.value) == (
        "Toolkit 'github' (personal: alice) — only its owner can use it."
    )
    assert mcp_server == []

    _add(service, people["admin"], name="ops", scope="instance")
    assert (await service.test(people["bob"], "ops")).tools
    assert (await service.test(people["alice"], "github")).tools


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
    _disable(bound_engine, "alice")

    for name in ("github", "plain"):
        with pytest.raises(ToolkitOwnerDisabled) as refused:
            await service.test(people["alice"], name)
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


async def test_an_instance_toolkit_outlives_its_adders_account(
    service, people, bound_engine, mcp_server
) -> None:
    _add(service, people["root"], name="ops", scope="instance")
    _disable(bound_engine, "root")

    result = await service.test(people["bob"], "ops")
    assert result.tools
    [client] = mcp_server
    assert client.headers == {"Authorization": f"Bearer {TOKEN}"}


async def test_a_server_that_fails_is_unreachable(service, people, monkeypatch) -> None:
    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise ConnectionRefusedError("no")

    monkeypatch.setattr(agno_mcp, "_build_fastmcp_client", refuse)
    _add(service, people["alice"])
    with pytest.raises(ToolkitUnreachable, match="mcp.acmedev.example.com"):
        await service.test(people["alice"], "github")


def test_an_instance_toolkits_header_masks_stored_data_and_a_personal_ones_logs_only(
    service, people
) -> None:
    """Only admins add instance toolkits, so their header values are instance
    values: a long one masks stored data too. A member's never does (F7)."""
    from vault import redact

    shared, mine = f"tok{uuid4().hex}", f"tok{uuid4().hex}"
    _add(
        service,
        people["admin"],
        name="shared",
        scope="instance",
        headers={"X-Key": SecretStr(shared)},
    )
    _add(service, people["alice"], name="mine", headers={"X-Key": SecretStr(mine)})

    service.reveal_headers(_stored(service, "shared"), actor=people["bob"])
    service.reveal_headers(_stored(service, "mine"), actor=people["alice"])

    assert shared in redact.stored_values()
    assert mine not in redact.stored_values()
    assert redact.redact(mine) == redact.MASK


def test_header_count_and_value_length_are_capped(service, people) -> None:
    """Each header value is a masked value in every log line (F19)."""
    many = {f"X-H{i}": SecretStr(f"v{i}-value") for i in range(MAX_HEADERS + 1)}
    with pytest.raises(InvalidToolkit, match="headers"):
        _add(service, people["alice"], headers=many)
    with pytest.raises(InvalidToolkit, match="headers"):
        _add(
            service,
            people["alice"],
            headers={"X-Key": SecretStr("v" * (MAX_HEADER_VALUE + 1))},
        )

    full = dict(list(many.items())[:MAX_HEADERS])
    _add(service, people["alice"], headers=full)
    with pytest.raises(InvalidToolkit, match="headers"):
        service.update(
            people["alice"],
            "github",
            changes={},
            headers={"X-More": SecretStr("more-value")},
        )


def test_a_person_keeps_a_bounded_number_of_personal_toolkits(
    service, people, monkeypatch
) -> None:
    monkeypatch.setattr(toolkits_service, "MAX_PERSONAL_TOOLKITS", 2)
    _add(service, people["alice"], name="one")
    _add(service, people["alice"], name="two")

    with pytest.raises(InvalidToolkit, match="personal toolkits"):
        _add(service, people["alice"], name="three")
    _add(service, people["bob"], name="one")  # each person has their own
    _add(service, people["admin"], name="shared", scope="instance")


def test_a_header_value_with_a_control_character_is_refused(service, people) -> None:
    """HTTP forbids them, and each one's JSON form is six times longer."""
    with pytest.raises(InvalidToolkit, match="control character"):
        _add(service, people["alice"], headers={"X-Key": SecretStr("ab\x01cd")})
    _add(service, people["alice"], headers={"X-Key": SecretStr("ab\tcd")})
