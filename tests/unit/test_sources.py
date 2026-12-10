"""sources.service: an ixora/v3 agent's secrets, managed IBM i connections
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
        self.removed: list[tuple[str, str | None]] = []
        self.status = "created"
        self.refuse: Exception | None = None

    def managed(self, agent_id: str) -> dict[str, Any]:
        return self.current

    def managed_of(self, agent_ids: Any) -> dict[str, Any]:
        return {a: self.current for a in agent_ids}

    def put_managed(self, actor, agent_id, source, **kwargs: Any) -> Any:
        if self.refuse is not None:
            raise self.refuse
        self.puts.append({"source": source, **kwargs})
        connection = SimpleNamespace(
            id=uuid4(), name=managed_name(agent_id, source), host=kwargs["host"],
            port=kwargs["port"], tls_fingerprint=kwargs["fingerprint"],
        )  # fmt: skip
        return connection, self.status

    def remove_managed(self, agent_id, source=None, *, actor=None) -> list[str]:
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
        lambda agent_id, spec, ids, conn, p: upserts.append(spec.name),
    )
    monkeypatch.setattr(sources_mod, "get_sources_service", lambda: service)
    return SimpleNamespace(
        service=service, vault=vault, connections=connections, rows=rows,
        supervisor=supervisor, bound=bound, validated=validated, upserts=upserts,
    )  # fmt: skip


def _row(source: str, doc: dict[str, Any], ids: dict[str, UUID]) -> SourceRow:
    return SourceRow("sales", source, doc["type"], doc, ids, None)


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
    assert env.vault.puts == []  # nothing rotated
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
