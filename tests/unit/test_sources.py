"""sources.service: an ixora/v3 agent's secrets, agent-owned connections
and Toolbox configuration, over fake connections, vault, bindings and
Toolbox supervisor (no database, no network, no Toolbox binary)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
import toolbox.service as toolbox_service
from pydantic import SecretStr

import runtime.bindings as bindings_mod
import sources.service as sources_mod
from app.errors import ApiError
from app.manifest import Bundle, compile_bundle
from auth.principals import Principal
from connections.service import (
    ConnectionManaged,
    InvalidConnection,
    managed_name,
)
from sources.service import SourceRow, SourcesService, source_tools
from tests.fixtures.dns import fake_source_dns
from tests.fixtures.manifests import stub_platform

ADAM = Principal(uuid4(), "adam", "member", False)
PIN = "sha256:" + "ab" * 32

PG = {
    "type": "postgres",
    "host": "db.example.com",
    "port": 5432,
    "database": "shop",
    "user": "reader",
    "password": "${SHOP_PASSWORD}",
}
IBMI = {"type": "ibmi", "host": "ibmi.example.com", "user": "agentsvc",
        "password": "${PROD_PASSWORD}"}  # fmt: skip


def _bundle(sources: dict[str, Any], **extra: Any) -> Bundle:
    tools = {}
    if "shop" in sources:
        tools["top_customers"] = {
            "type": "postgres-sql",
            "source": "shop",
            "description": "Top customers",
            "statement": "SELECT 1",
        }
    return Bundle.model_validate(
        {
            "manifest": {
                "apiVersion": "ixora/v3",
                "kind": "Agent",
                "id": "sales",
                "name": "Sales",
                "sources": sources,
                "tools": tools,
            },
            **extra,
        }
    )


class _Vault:
    def __init__(self) -> None:
        self.values: dict[UUID, str] = {}
        self.puts: list[str] = []
        self.deleted: list[UUID] = []

    def put(self, *, owner_id, kind, name, value, secret_id=None, **_: Any) -> Any:
        assert kind == "agent.source.secret"
        secret_id = secret_id or uuid4()
        self.values[secret_id] = value.get_secret_value()
        self.puts.append(name)
        return SimpleNamespace(id=secret_id)

    def reveal(self, secret_id: UUID, **_: Any) -> SecretStr:
        return SecretStr(self.values[secret_id])

    def delete(self, secret_id: UUID, **_: Any) -> None:
        self.deleted.append(secret_id)


class _Connections:
    def __init__(self) -> None:
        self.current: dict[str, Any] = {}
        self.puts: list[dict[str, Any]] = []
        self.stored: list[dict[str, Any]] = []
        self.removed: list[tuple[str, str | None]] = []
        self.status = "created"
        self.refuse: Exception | None = None

    def agent_owned(self, agent_id: str) -> dict[str, Any]:
        return self.current

    def agent_owned_of(self, agent_ids: Any) -> dict[str, Any]:
        return {a: self.current for a in agent_ids}

    def put_agent_owned(self, actor, agent_id, source, **kwargs: Any) -> Any:
        self.stored.append({"source": source, "owner": actor.name, **kwargs})
        return SimpleNamespace(
            id=uuid4(), name=managed_name(agent_id, source), access="read_only"
        )

    def sign_on_agent_owned(self, actor, agent_id, source, **kwargs: Any) -> Any:
        if self.refuse is not None:
            raise self.refuse
        self.puts.append({"source": source, **kwargs})
        connection = SimpleNamespace(
            id=uuid4(), name=managed_name(agent_id, source), host=kwargs["host"],
            port=kwargs["port"], tls_fingerprint=kwargs["fingerprint"],
        )  # fmt: skip
        return connection, self.status

    def remove_agent_owned(self, agent_id, source=None, *, actor=None) -> list[str]:
        self.removed.append((agent_id, source))
        return [f"{agent_id}.{source}"]


class _Supervisor:
    def __init__(self) -> None:
        self.restarted: list[str] = []
        self.stopped: list[str] = []

    def restart(self, agent_id: str) -> None:
        self.restarted.append(agent_id)

    def stop(self, agent_id: str) -> None:
        self.stopped.append(agent_id)

    def state(self, agent_id: str) -> str:
        return "stopped"

    def error(self, agent_id: str) -> None:
        return None


@pytest.fixture
def env(monkeypatch) -> SimpleNamespace:
    stub_platform(monkeypatch)
    fake_source_dns(monkeypatch)
    vault, connections, supervisor = _Vault(), _Connections(), _Supervisor()
    bound: list[tuple[str, str, UUID, str]] = []
    validated: list[dict[str, Any]] = []
    bindings = SimpleNamespace(
        bind_managed=lambda p, a, slot, cid, surface: bound.append(
            (a, slot, cid, surface)
        )
    )
    monkeypatch.setattr(sources_mod, "get_connections_service", lambda: connections)
    monkeypatch.setattr(bindings_mod, "get_bindings_service", lambda: bindings)
    monkeypatch.setattr(toolbox_service, "get_supervisor", lambda: supervisor)
    monkeypatch.setattr(toolbox_service, "available", lambda: True)
    monkeypatch.setattr(
        toolbox_service,
        "validate",
        lambda sources, tools, prebuilt, env: validated.append(
            {"sources": sources, "tools": tools, "env": env}
        ),
    )
    service = SourcesService(engine=MagicMock(), vault=vault)  # type: ignore[arg-type]
    rows: dict[str, SourceRow] = {}
    upserts: list[str] = []
    monkeypatch.setattr(service, "rows", lambda agent_id: rows)
    monkeypatch.setattr(
        service,
        "_upsert",
        lambda agent_id, spec, conn, access, p: upserts.append(spec.name),
    )
    monkeypatch.setattr(sources_mod, "get_sources_service", lambda: service)
    return SimpleNamespace(
        service=service, vault=vault, connections=connections, rows=rows,
        supervisor=supervisor, bound=bound, validated=validated, upserts=upserts,
    )  # fmt: skip


def _row(source: str, doc: dict[str, Any], ids: dict[str, UUID]) -> SourceRow:
    return SourceRow("sales", source, doc["type"], doc, ids, uuid4())


def test_prepare_refuses_a_missing_secret(env) -> None:
    compiled = compile_bundle(_bundle({"shop": PG}))
    with pytest.raises(ApiError) as caught:
        env.service.prepare(compiled, _bundle({"shop": PG}), ADAM)
    assert (caught.value.status_code, caught.value.error_id) == (400, "secret_missing")
    assert caught.value.extra == {"names": ["SHOP_PASSWORD"]}


def test_prepare_refuses_a_value_toolbox_would_change(env) -> None:
    bundle = _bundle({"shop": PG}, secrets={"SHOP_PASSWORD": "a\nb"})
    with pytest.raises(ApiError) as caught:
        env.service.prepare(compile_bundle(bundle), bundle, ADAM)
    assert caught.value.error_id == "secret_invalid"
    assert "line break" in caught.value.detail
    assert "a\nb" not in caught.value.detail


def test_prepare_refuses_without_the_toolbox_binary(env, monkeypatch) -> None:
    monkeypatch.setattr(toolbox_service, "available", lambda: False)
    bundle = _bundle({"shop": PG}, secrets={"SHOP_PASSWORD": "pw"})
    with pytest.raises(ApiError) as caught:
        env.service.prepare(compile_bundle(bundle), bundle, ADAM)
    assert (caught.value.status_code, caught.value.error_id) == (
        501,
        "toolbox_not_installed",
    )


def test_prepare_masks_secrets_in_toolbox_refusals(env, monkeypatch) -> None:
    def rejected(*_: Any) -> None:
        raise toolbox_service.ToolboxRejected("login failed for pw-123")

    monkeypatch.setattr(toolbox_service, "validate", rejected)
    bundle = _bundle({"shop": PG}, secrets={"SHOP_PASSWORD": "pw-123"})
    with pytest.raises(ApiError) as caught:
        env.service.prepare(compile_bundle(bundle), bundle, ADAM)
    assert (caught.value.status_code, caught.value.error_id) == (
        422,
        "toolbox_rejected",
    )
    assert caught.value.detail == "login failed for ***"


def test_prepare_validates_toolbox_and_signs_on_to_ibmi(env) -> None:
    bundle = _bundle(
        {"shop": PG, "prod": IBMI},
        secrets={"SHOP_PASSWORD": "pw", "PROD_PASSWORD": "ibm"},
        pins={"prod": PIN},
    )
    prepared = env.service.prepare(compile_bundle(bundle), bundle, ADAM)
    # Toolbox gets only its own sources' secrets.
    [validated] = env.validated
    assert list(validated["sources"]) == ["shop"]
    assert validated["env"] == {"SHOP_PASSWORD": "pw"}
    [put] = env.connections.puts
    assert put["source"] == "prod"
    assert put["password"].get_secret_value() == "ibm"
    assert (put["host"], put["port"], put["fingerprint"]) == (
        "ibmi.example.com",
        8076,
        PIN,
    )
    assert prepared.changed == {"SHOP_PASSWORD", "PROD_PASSWORD"}


def test_a_new_ibmi_source_needs_a_pin(env) -> None:
    bundle = _bundle({"prod": IBMI}, secrets={"PROD_PASSWORD": "ibm"})
    with pytest.raises(ApiError) as caught:
        env.service.prepare(compile_bundle(bundle), bundle, ADAM)
    assert caught.value.error_id == "source_pin_required"
    assert caught.value.extra == {"sources": ["prod"]}


def test_an_unmoved_ibmi_source_keeps_its_pin(env) -> None:
    env.connections.current = {
        "prod": SimpleNamespace(host="ibmi.example.com", port=8076, tls_fingerprint=PIN)
    }
    bundle = _bundle({"prod": IBMI}, secrets={"PROD_PASSWORD": "ibm"})
    env.service.prepare(compile_bundle(bundle), bundle, ADAM)
    assert env.connections.puts[0]["fingerprint"] == PIN


def test_a_sign_on_refusal_is_answered_as_the_connection_routes_do(env) -> None:
    env.connections.refuse = InvalidConnection("bad host")
    bundle = _bundle(
        {"prod": IBMI}, secrets={"PROD_PASSWORD": "ibm"}, pins={"prod": PIN}
    )
    with pytest.raises(ApiError) as caught:
        env.service.prepare(compile_bundle(bundle), bundle, ADAM)
    assert (caught.value.status_code, caught.value.detail) == (
        422,
        "sources.prod: bad host",
    )


def test_discard_removes_only_created_connections(env) -> None:
    bundle = _bundle(
        {"prod": IBMI}, secrets={"PROD_PASSWORD": "ibm"}, pins={"prod": PIN}
    )
    prepared = env.service.prepare(compile_bundle(bundle), bundle, ADAM)
    prepared.discard()
    assert env.connections.removed == [("sales", "prod")]
    env.connections.removed.clear()
    env.connections.status = "updated"
    prepared = env.service.prepare(compile_bundle(bundle), bundle, ADAM)
    prepared.discard()
    assert env.connections.removed == []


def test_a_stored_secret_is_reused(env) -> None:
    secret_id = uuid4()
    env.vault.values[secret_id] = "pw"
    env.rows["shop"] = _row(
        "shop", {**PG, "access": "read_only"}, {"SHOP_PASSWORD": secret_id}
    )
    bundle = _bundle({"shop": PG})
    compiled = compile_bundle(bundle)
    prepared = env.service.prepare(compiled, bundle, ADAM)
    assert prepared.changed == set()
    results = env.service.store(compiled, prepared, ADAM, "surface-1")
    assert [(r.name, r.status) for r in results] == [("shop", "unchanged")]
    # Sealed again under the applier, with the same id and value.
    assert env.vault.puts == ["sales/SHOP_PASSWORD"]
    assert env.vault.values == {secret_id: "pw"}
    [stored] = env.connections.stored
    assert stored["secret_ids"] == {"SHOP_PASSWORD": secret_id}
    assert stored["owner"] == "adam"
    assert env.supervisor.restarted == ["sales"]


def test_store_writes_secrets_binds_and_removes_dropped_sources(env) -> None:
    old_secret = uuid4()
    env.vault.values[old_secret] = "gone"
    env.rows["legacy"] = _row(
        "legacy",
        {"type": "mysql", "host": "h", "password": "${LEGACY_PASSWORD}"},
        {"LEGACY_PASSWORD": old_secret},
    )
    bundle = _bundle(
        {"shop": PG, "prod": IBMI},
        secrets={"SHOP_PASSWORD": "pw", "PROD_PASSWORD": "ibm"},
        pins={"prod": PIN},
    )
    compiled = compile_bundle(bundle)
    prepared = env.service.prepare(compiled, bundle, ADAM)
    results = env.service.store(compiled, prepared, ADAM, "surface-2")
    assert [(r.name, r.engine, r.status) for r in results] == [
        ("shop", "toolbox", "created"),
        ("prod", "ibmi", "created"),
        ("legacy", "toolbox", "removed"),
    ]
    assert sorted(env.vault.puts) == ["sales/PROD_PASSWORD", "sales/SHOP_PASSWORD"]
    assert env.vault.deleted == [old_secret]
    [(agent, slot, _, surface)] = env.bound
    assert (agent, slot, surface) == ("sales", "prod", "surface-2")
    assert ("sales", "legacy") in env.connections.removed
    assert env.upserts == ["shop", "prod"]
    prod = next(r for r in results if r.name == "prod")
    assert prod.connection == "sales.prod"
    assert "validate_and_run_sql" in prod.tools
    assert next(r for r in results if r.name == "shop").tools == ["top_customers"]


def test_an_ibmi_only_agent_never_touches_toolbox(env, monkeypatch) -> None:
    monkeypatch.setattr(toolbox_service, "available", lambda: False)
    bundle = _bundle(
        {"prod": IBMI}, secrets={"PROD_PASSWORD": "ibm"}, pins={"prod": PIN}
    )
    compiled = compile_bundle(bundle)
    prepared = env.service.prepare(compiled, bundle, ADAM)
    env.service.store(compiled, prepared, ADAM, "s")
    assert env.validated == [] and env.supervisor.restarted == []


def test_load_renders_the_running_version_with_its_secrets(env, monkeypatch) -> None:
    bundle = _bundle({"shop": PG}, secrets={"SHOP_PASSWORD": "pw"})
    compiled = compile_bundle(bundle)
    secret_id = uuid4()
    env.vault.values[secret_id] = "pw"
    env.rows["shop"] = _row("shop", PG, {"SHOP_PASSWORD": secret_id})
    import runtime.agents as agents_mod

    monkeypatch.setattr(
        agents_mod,
        "stored_agent",
        lambda agent_id: SimpleNamespace(config=compiled.config),
    )
    config_yaml, secrets = env.service.load("sales")
    assert secrets == {"SHOP_PASSWORD": "pw"}
    assert "top_customers" in config_yaml
    assert "pw" not in config_yaml


def test_load_is_none_without_toolbox_sources(env, monkeypatch) -> None:
    bundle = _bundle({"prod": IBMI})
    compiled = compile_bundle(bundle)
    import runtime.agents as agents_mod

    monkeypatch.setattr(
        agents_mod,
        "stored_agent",
        lambda agent_id: SimpleNamespace(config=compiled.config),
    )
    assert env.service.load("sales") is None


def test_forget_removes_connections_secrets_and_the_child(env) -> None:
    secret_id = uuid4()
    env.rows["shop"] = _row("shop", PG, {"SHOP_PASSWORD": secret_id})
    env.service.forget("sales")
    assert env.connections.removed == [("sales", None)]
    assert env.vault.deleted == [secret_id]
    assert env.supervisor.stopped == ["sales"]


def test_views_show_sources_without_secret_values(env) -> None:
    bundle = _bundle({"shop": PG, "prod": IBMI})
    compiled = compile_bundle(bundle)
    env.connections.current = {"prod": SimpleNamespace(name="sales.prod")}
    views = {
        v.name: v for v in env.service.views_of({"sales": compiled.config})["sales"]
    }
    shop, prod = views["shop"], views["prod"]
    assert (shop.engine, shop.access, shop.state, shop.connection) == (
        "toolbox",
        "read_only",
        "stopped",
        None,
    )
    assert (prod.engine, prod.connection, prod.state) == ("ibmi", "sales.prod", "bound")
    # The document with its references as text, and the names it references.
    assert shop.config["password"] == PG["password"]
    assert shop.secrets and all(f"${{{n}}}" in str(shop.config) for n in shop.secrets)
    assert prod.tools and all(t.description for t in prod.tools)
    assert env.service.views_of({"v2": {"metadata": {}}}) == {}


def test_source_tools_follow_the_definition(env) -> None:
    bundle = Bundle.model_validate(
        {
            "manifest": {
                "apiVersion": "ixora/v3",
                "kind": "Agent",
                "id": "sales",
                "name": "Sales",
                "sources": {"shop": PG},
                "prebuilt": [{"source": "shop", "toolsets": ["data"]}],
            }
        }
    )
    compiled = compile_bundle(bundle)
    assert compiled.v3 is not None
    assert source_tools(compiled.definition) == {
        name: spec.tools for name, spec in compiled.v3.sources.items()
    }


def test_managed_connection_names() -> None:
    assert managed_name("sales", "prod") == "sales.prod"
    long_id = "a" * 70
    assert managed_name(long_id, "prod").startswith("agent-")
    assert managed_name(long_id, "prod").endswith(".prod")


def test_a_managed_connection_refusal_is_409() -> None:
    from connections.router import _refusal

    error = _refusal(ConnectionManaged("sales.prod", "sales"))
    assert (error.status_code, error.error_id) == (409, "connection_managed")
    assert error.extra == {"agent": "sales"}


def test_a_referenced_host_keeps_its_pin(env) -> None:
    env.connections.current = {
        "prod": SimpleNamespace(host="ibmi.example.com", port=8076, tls_fingerprint=PIN)
    }
    source = {**IBMI, "host": "${PROD_HOST}"}
    bundle = _bundle(
        {"prod": source},
        secrets={"PROD_PASSWORD": "ibm", "PROD_HOST": "ibmi.example.com"},
    )
    env.service.prepare(compile_bundle(bundle), bundle, ADAM)
    assert env.connections.puts[0]["fingerprint"] == PIN
    assert env.connections.puts[0]["host"] == "ibmi.example.com"


ROOT = Principal(uuid4(), "root", "admin", True)


def test_a_moved_source_needs_its_values_sent_again(env) -> None:
    """A stored value is reused only where nothing else about the source
    changed: an apply (an admin's included) that moves it must send it."""
    secret_id = uuid4()
    env.vault.values[secret_id] = "member-pw"
    env.rows["shop"] = _row(
        "shop", {**PG, "access": "read_only"}, {"SHOP_PASSWORD": secret_id}
    )
    moved = _bundle({"shop": {**PG, "host": "elsewhere.example.com"}})
    with pytest.raises(ApiError) as caught:
        env.service.prepare(compile_bundle(moved), moved, ROOT)
    assert (caught.value.error_id, caught.value.extra["names"]) == (
        "secret_missing",
        ["SHOP_PASSWORD"],
    )
    assert env.validated == []  # nothing reached Toolbox

    sent = _bundle(
        {"shop": {**PG, "host": "elsewhere.example.com"}},
        secrets={"SHOP_PASSWORD": "admin-pw"},
    )
    env.service.prepare(compile_bundle(sent), sent, ROOT)
    assert env.validated[-1]["env"] == {"SHOP_PASSWORD": "admin-pw"}


def test_a_referenced_host_sent_anew_needs_the_password_too(env) -> None:
    host_id, password_id = uuid4(), uuid4()
    env.vault.values |= {host_id: "ibmi.example.com", password_id: "pw"}
    source = {**IBMI, "host": "${PROD_HOST}"}
    env.rows["prod"] = _row(
        "prod",
        {**source, "port": 8076},
        {"PROD_HOST": host_id, "PROD_PASSWORD": password_id},
    )
    env.connections.current = {
        "prod": SimpleNamespace(host="ibmi.example.com", port=8076, tls_fingerprint=PIN)
    }
    bundle = _bundle(
        {"prod": source},
        secrets={"PROD_HOST": "attacker.example.com"},
        pins={"prod": PIN},
    )
    with pytest.raises(ApiError) as caught:
        env.service.prepare(compile_bundle(bundle), bundle, ROOT)
    assert caught.value.extra["names"] == ["PROD_PASSWORD"]

    # A new pin for an unmoved source counts as a move as well.
    bundle = _bundle({"prod": source}, pins={"prod": "sha256:" + "cd" * 32})
    with pytest.raises(ApiError) as caught:
        env.service.prepare(compile_bundle(bundle), bundle, ROOT)
    assert sorted(caught.value.extra["names"]) == ["PROD_HOST", "PROD_PASSWORD"]


def test_sqlite_sources_are_for_admins(env) -> None:
    from sources.service import check_applier

    bundle = _bundle({"inv": {"type": "sqlite", "database": "/data/inv.db"}})
    compiled = compile_bundle(bundle)
    with pytest.raises(ApiError) as caught:
        check_applier(compiled, ADAM)
    assert (caught.value.status_code, caught.value.error_id) == (
        403,
        "sqlite_admin_only",
    )
    check_applier(compiled, ROOT)


@pytest.mark.parametrize(
    "source",
    [
        {"host": host}
        for host in (
            "agentos-db",
            "localhost",
            "127.0.0.1",
            "::1",
            "[::1]",
            "0.0.0.0",
            "API",
            "AGENTOS-DB.",
            # Its address, its container name, and this container.
            "10.89.30.4",
            "ixora-tb-db",
            "api-container",
            "::ffff:10.89.30.4",
            # A name that resolves to loopback, link-local, or partly inside.
            "localtest.me",
            "metadata.example",
            "dual.example",
            # Not one host: pgx dials each of a list, a port goes in port.
            "x.invalid,agentos-db",
            "db.example.com,tb-demo-pg",
            "agentos-db:5432",
            "db.example.com/x",
            "u@db.example.com",
            "db.example.com agentos-db",
            "",
            # Fails closed when it does not resolve.
            "nowhere.invalid",
        )
    ]
    + [
        {"host": "db.example.com", "queryParams": {"host": "agentos-db"}},
        {"host": "db.example.com", "queryParams": {"HostAddr": "10.89.30.4"}},
        {"host": "db.example.com", "queryParams": {"service": "x"}},
        {"host": 5432},
        {"uri": "neo4j://agentos-db:7687"},
        {"baseUrl": "http://127.0.0.1:8000/api"},
        {"base_url": "https://metadata.example"},
        {"addresses": ["db.example.com:9200", "localhost:9200"]},
        {"address": "agentos-db:6379"},
        {"uri": "mongodb://u:p@db.example.com,agentos-db/x"},
    ],
)
def test_a_member_cannot_point_a_source_at_the_stack(
    env, source: dict[str, Any]
) -> None:
    from sources.service import check_applier

    bundle = _bundle({"shop": {**PG, **source}})
    compiled = compile_bundle(bundle)
    with pytest.raises(ApiError) as caught:
        check_applier(compiled, ADAM)
    assert caught.value.error_id == "source_host_refused"
    check_applier(compiled, ROOT)


@pytest.mark.parametrize(
    "source",
    [
        {"host": "db.example.com"},
        {"host": "DB.example.com."},
        {"host": "tb-demo-pg"},
        {"host": "203.0.113.10"},
        {"host": "db.example.com", "queryParams": {"sslmode": "disable"}},
        {"baseUrl": "https://u:p@db.example.com:8443/api"},
        {"addresses": ["db.example.com:9200", "[2001:db8::1]:9200"]},
        {"host": "${DB_HOST}"},  # checked once its value is known
    ],
)
def test_a_member_may_point_a_source_at_another_database(
    env, source: dict[str, Any]
) -> None:
    from sources.service import check_applier

    check_applier(compile_bundle(_bundle({"shop": {**PG, **source}})), ADAM)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("host", "agentos-db"),
        ("host", "10.89.30.4"),
        ("host", "x.invalid,tb-demo-pg"),
        ("baseUrl", "http://localhost:8000"),
    ],
)
def test_a_referenced_host_is_checked_once_its_value_is_known(
    env, field: str, value: str
) -> None:
    bundle = _bundle(
        {"shop": {**PG, field: "${DB_HOST}"}},
        secrets={"DB_HOST": value, "SHOP_PASSWORD": "pw"},
    )
    with pytest.raises(ApiError) as caught:
        env.service.prepare(compile_bundle(bundle), bundle, ADAM)
    assert caught.value.error_id == "source_host_refused"


def test_views_mask_literal_credentials(env) -> None:
    from app.manifest.v3 import credential_literals
    from sources.service import masked_config

    doc = {
        **PG,
        "queryParams": {
            "password": "shop-ro-pass",
            "sslmode": "disable",
            "pass": "PASSSECRET",
            "pwd": "PWDSECRET",
            "authSource": "admin",
        },
        "uri": "mongodb://u:hunter2@h/db",
        "ref": "mongodb://u:${PW}@h/db",
        # Go's URL parser ends the user info at the last @.
        "baseUrl": "https://fvuser:Hunter2@secretpart@example.invalid/api",
        "headers": {
            "Authorization": "Bearer abc",
            "X-Trace": "1",
            "Cookie": "session=COOKIESECRET",
            "X-Auth": "XAUTHSECRET",
            "X-Ref": "${TOKEN}",
        },
    }
    masked = masked_config(doc)
    assert masked["password"] == "${SHOP_PASSWORD}"
    assert masked["queryParams"] == {
        "password": "***",
        "sslmode": "disable",
        "pass": "***",
        "pwd": "***",
        "authSource": "admin",
    }
    assert masked["uri"] == "mongodb://u:***@h/db"
    assert masked["ref"] == "mongodb://u:${PW}@h/db"
    assert masked["baseUrl"] == "https://fvuser:***@example.invalid/api"
    assert masked["headers"] == {
        "Authorization": "***",
        "X-Trace": "***",
        "Cookie": "***",
        "X-Auth": "***",
        "X-Ref": "${TOKEN}",
    }
    assert "secretpart" not in str(masked) and "SECRET" not in str(masked)
    # Apply warns about the same fields.
    assert sorted(credential_literals(doc)) == sorted(
        [
            "queryParams.password",
            "queryParams.pass",
            "queryParams.pwd",
            "uri",
            "baseUrl",
            "headers.Authorization",
            "headers.X-Trace",
            "headers.Cookie",
            "headers.X-Auth",
        ]
    )


def test_a_check_reveals_for_its_caller(env, monkeypatch) -> None:
    seen: list[dict[str, Any]] = []
    secret_id = uuid4()
    env.vault.values[secret_id] = "pw"
    real = env.vault.reveal

    def reveal(secret_id: UUID, **kwargs: Any) -> SecretStr:
        seen.append(kwargs)
        return real(secret_id)

    monkeypatch.setattr(env.vault, "reveal", reveal)
    bundle = _bundle({"shop": PG})
    compiled = compile_bundle(bundle)
    env.rows["shop"] = _row("shop", PG, {"SHOP_PASSWORD": secret_id})
    env.service.check(ADAM, "sales", compiled.config)
    assert seen[-1]["purpose"] == "source.check"
    assert (seen[-1]["actor"], seen[-1]["via"]) == ("adam", ADAM.via)
