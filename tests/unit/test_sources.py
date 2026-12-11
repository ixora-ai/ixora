"""sources.service: an ixora/v3 agent's secrets, agent-owned connections
and Toolbox configuration, over fake connections, vault and Toolbox
supervisor (no database, no network, no Toolbox binary)."""

from __future__ import annotations

import copy
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
import toolbox.service as toolbox_service
import yaml
from pydantic import SecretStr

import sources.service as sources_mod
from app.errors import ApiError
from app.manifest import Bundle, compile_bundle
from auth.principals import Principal
from connections.service import (
    ConnectionManaged,
    ConnectionsService,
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
                # The built-in IBM i tools attach only through prebuilt.
                **(
                    {"prebuilt": [{"source": "prod", "toolsets": ["sql"]}]}
                    if "prod" in sources
                    else {}
                ),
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


def _conn(**fields: Any) -> SimpleNamespace:
    """A fake stored connection with what sources.service reads."""
    base: dict[str, Any] = {
        "id": uuid4(), "name": "c", "type": "postgres", "scope": "personal",
        "owner": "adam", "owner_id": ADAM.id, "agent_id": None, "access": "read_only",
        "config": {}, "secrets": {}, "credential_version": 1, "owner_disabled": False,
    }  # fmt: skip
    base.update(fields)
    conn = SimpleNamespace(**base)
    conn.document = lambda: {"type": conn.type, **conn.config, "access": conn.access}
    conn.secret_names = lambda: sorted(conn.secrets)
    return conn


class _Connections:
    def __init__(self) -> None:
        self.current: dict[str, Any] = {}
        self.puts: list[dict[str, Any]] = []
        self.stored: list[dict[str, Any]] = []
        self.removed: list[tuple[str, str | None]] = []
        self.status = "created"
        self.refuse: Exception | None = None
        # Stored connections by id, and by name for resolve.
        self.known: dict[UUID, Any] = {}
        self.checked: list[UUID] = []
        self.revealed: list[dict[str, Any]] = []
        # The real admit and count steps of a sign-on (no database needed).
        self.signing = ConnectionsService()

    def toolbox_sign_on(self, actor: Principal) -> Any:
        return self.signing.toolbox_sign_on(actor)

    def add(self, **fields: Any) -> Any:
        conn = _conn(**fields)
        self.known[conn.id] = conn
        return conn

    def resolve(self, principal, name: str) -> Any:
        for conn in self.known.values():
            if conn.name == name and conn.agent_id is None:
                return conn
        raise ApiError(400, "source_connection_not_found", name)

    def by_ids(self, ids: Any) -> dict[UUID, Any]:
        return {i: self.known[i] for i in ids if i in self.known}

    def source_values(self, connection_id, *, purpose, actor, **audit: Any) -> Any:
        conn = self.known[connection_id]
        self.revealed.append({"id": connection_id, "purpose": purpose, **audit})
        return conn, {n: SecretStr(v) for n, v in conn.secrets.items()}

    def check_source(self, actor, connection_id) -> Any:
        self.checked.append(connection_id)
        return self.known[connection_id]

    def agent_owned(self, agent_id: str) -> dict[str, Any]:
        return self.current

    def agent_owned_of(self, agent_ids: Any) -> dict[str, Any]:
        return {a: self.current for a in agent_ids}

    def put_agent_owned(self, actor, agent_id, source, **kwargs: Any) -> Any:
        self.stored.append({"source": source, "owner": actor.name, **kwargs})
        conn = _conn(
            id=kwargs.get("connection_id") or uuid4(),
            name=managed_name(agent_id, source),
            type=kwargs["type_"],
            agent_id=agent_id,
            owner=actor.name,
            owner_id=actor.id,
        )
        self.known[conn.id] = conn
        return conn

    def sign_on_agent_owned(self, actor, agent_id, source, **kwargs: Any) -> Any:
        if self.refuse is not None:
            raise self.refuse
        self.puts.append({"source": source, **kwargs})
        connection = _conn(
            name=managed_name(agent_id, source), host=kwargs["host"], type="ibmi",
            port=kwargs["port"], tls_fingerprint=kwargs["fingerprint"],
            agent_id=agent_id, owner=actor.name,
        )  # fmt: skip
        self.known[connection.id] = connection
        return connection, self.status

    def remove_agent_owned(self, agent_id, source=None, *, actor=None) -> list[str]:
        self.removed.append((agent_id, source))
        return [f"{agent_id}.{source}"]


class _Supervisor:
    """Records the drains and stops it is asked for."""

    AGENTS = ("sales", "crm", "hr")

    def __init__(self) -> None:
        self.drains: list[Any] = []

    @property
    def restarted(self) -> list[str]:
        """The agents a drain matched, in order."""
        return [
            agent
            for match in self.drains
            for agent in self.AGENTS
            if match(toolbox_service.ProcessKey("agent", agent, 1, ()))
        ]

    def drain(self, match: Any) -> int:
        self.drains.append(match)
        return 0

    def state(self, match: Any) -> tuple[str, int, None]:
        return "stopped", 0, None


@pytest.fixture
def env(monkeypatch) -> SimpleNamespace:
    stub_platform(monkeypatch)
    fake_source_dns(monkeypatch)
    vault, connections, supervisor = _Vault(), _Connections(), _Supervisor()
    validated: list[dict[str, Any]] = []
    monkeypatch.setattr(sources_mod, "get_connections_service", lambda: connections)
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
    monkeypatch.setattr(service, "rows_of", lambda ids: {a: rows for a in ids})
    dropped: list[str] = []
    monkeypatch.setattr(service, "_drop_row", lambda a, source: dropped.append(source))
    monkeypatch.setattr(
        service,
        "_upsert",
        lambda agent_id, spec, conn, access, p: upserts.append(spec.name),
    )
    monkeypatch.setattr(sources_mod, "get_sources_service", lambda: service)
    return SimpleNamespace(
        service=service, vault=vault, connections=connections, rows=rows,
        supervisor=supervisor, validated=validated, upserts=upserts,
        dropped=dropped,
    )  # fmt: skip


def _row(
    source: str, doc: dict[str, Any], ids: dict[str, UUID], **extra: Any
) -> SourceRow:
    return SourceRow("sales", source, doc["type"], doc, ids, uuid4(), **extra)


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
    # Toolbox gets only its own sources' secrets: the inline sources alone
    # (the applier's sign-on), then the whole configuration.
    sign_on, validated = env.validated
    assert sign_on["tools"] == {} and list(sign_on["sources"]) == ["shop"]
    assert list(validated["tools"]) == ["top_customers"]
    assert list(validated["sources"]) == ["shop"]
    assert validated["env"] == {"IXS0_SHOP_PASSWORD": "pw"}
    assert validated["sources"]["shop"]["password"] == "${IXS0_SHOP_PASSWORD}"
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
    results = env.service.store(compiled, prepared, ADAM)
    assert [(r.name, r.status) for r in results] == [("shop", "unchanged")]
    # Sealed again under the applier, with the same id and value.
    assert env.vault.puts == ["sales/SHOP_PASSWORD"]
    assert env.vault.values == {secret_id: "pw"}
    [stored] = env.connections.stored
    assert stored["secret_ids"] == {"SHOP_PASSWORD": secret_id}
    assert stored["owner"] == "adam"
    assert env.supervisor.restarted == ["sales"]


def test_store_writes_secrets_and_removes_dropped_sources(env) -> None:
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
    results = env.service.store(compiled, prepared, ADAM)
    assert [(r.name, r.engine, r.status) for r in results] == [
        ("shop", "toolbox", "created"),
        ("prod", "ibmi", "created"),
        ("legacy", "toolbox", "removed"),
    ]
    assert sorted(env.vault.puts) == ["sales/PROD_PASSWORD", "sales/SHOP_PASSWORD"]
    assert env.vault.deleted == [old_secret]
    assert ("sales", "legacy") in env.connections.removed
    assert env.upserts == ["shop", "prod"]
    prod = next(r for r in results if r.name == "prod")
    assert prod.connection is not None and prod.connection.name == "sales.prod"
    assert prod.connection.agent_owned and prod.enforced_by == "statement_gate"
    assert "validate_and_run_sql" in prod.tools
    assert next(r for r in results if r.name == "shop").tools == ["top_customers"]


def test_an_ibmi_only_agent_never_touches_toolbox(env, monkeypatch) -> None:
    monkeypatch.setattr(toolbox_service, "available", lambda: False)
    bundle = _bundle(
        {"prod": IBMI}, secrets={"PROD_PASSWORD": "ibm"}, pins={"prod": PIN}
    )
    compiled = compile_bundle(bundle)
    prepared = env.service.prepare(compiled, bundle, ADAM)
    env.service.store(compiled, prepared, ADAM)
    assert env.validated == [] and env.supervisor.restarted == []


def _load_env(env, monkeypatch) -> tuple[Any, Any]:
    """``sales`` at version 1 on a stored connection ``shop``, its key."""
    import db.session

    shop = env.connections.add(
        name="shop", config={k: v for k, v in PG.items() if k != "type"},
        secrets={"SHOP_PASSWORD": "pw"}, credential_version=3,
    )  # fmt: skip
    compiled = compile_bundle(_bundle({"shop": PG}))
    config = copy.deepcopy(compiled.config)
    config["dependencies"]["sources"] = {
        "shop": {"type": "postgres", "connection": str(shop.id), "access": "read_only"}
    }
    versions = {1: config}
    monkeypatch.setattr(
        db.session,
        "get_postgres_db",
        lambda: SimpleNamespace(
            get_config=lambda agent_id, version=None: {"config": versions[version or 1]}
        ),
    )
    key = env.service.agent_key("sales", 1, config)
    return shop, key


def test_agent_key_names_each_toolbox_source_on_its_connection(
    env, monkeypatch
) -> None:
    shop, key = _load_env(env, monkeypatch)
    assert key == toolbox_service.ProcessKey(
        "agent", "sales", 1, (("shop", str(shop.id), 3),)
    )
    other = env.connections.add(name="mine", credential_version=7)
    config = {"dependencies": {"toolbox": {"sources": {"shop": PG}}, "sources": {}}}
    overridden = env.service.agent_key("sales", 1, config, {"shop": other.id})
    assert overridden is not None and overridden.kind == "override"
    assert overridden.sources == (("shop", str(other.id), 7),)
    from runtime.resolve import SourceConnectionGone

    with pytest.raises(SourceConnectionGone):
        env.service.agent_key("sales", 1, config)  # no connection recorded
    assert env.service.agent_key("sales", 1, {"dependencies": {}}) is None


def test_load_renders_the_keys_version_with_its_secrets(env, monkeypatch) -> None:
    shop, key = _load_env(env, monkeypatch)
    rendered = env.service.load(key, ADAM, "r1")
    assert rendered.env == {"IXS0_SHOP_PASSWORD": "pw"}
    assert "top_customers" in rendered.config
    assert "pw" not in rendered.config
    assert "pool_max_conns" in rendered.config
    assert rendered.audit["shop"].ran_as == "reader@db.example.com/shop"
    assert env.connections.revealed == [
        {
            "id": shop.id,
            "purpose": "toolbox.start",
            "via": "agent",
            "agent_id": "sales",
            "run_id": "r1",
        }
    ]


@pytest.mark.parametrize(
    ("applied", "override_access"),
    [("read_only", "read_write"), ("read_write", "read_only")],
)
def test_an_override_process_signs_on_as_the_override_never_wider(
    env, monkeypatch, applied: str, override_access: str
) -> None:
    """An ``override`` process renders the overridden source from the
    override connection, with the narrower of the source's applied access
    and the connection's, on the fixed tools' source and on its ``__free``
    copy alike."""
    import db.session

    raw = _bundle({"shop": PG}).model_dump(by_alias=True, exclude_none=True)
    raw["manifest"]["prebuilt"] = [{"source": "shop", "toolsets": ["data"]}]
    config = copy.deepcopy(compile_bundle(Bundle.model_validate(raw)).config)
    config["dependencies"]["sources"] = {
        "shop": {"type": "postgres", "connection": str(uuid4()), "access": applied}
    }
    monkeypatch.setattr(
        db.session,
        "get_postgres_db",
        lambda: SimpleNamespace(get_config=lambda *a, **k: {"config": config}),
    )
    mine = env.connections.add(
        name="my_shop", access=override_access,
        config={**{k: v for k, v in PG.items() if k != "type"}, "user": "member"},
        secrets={"SHOP_PASSWORD": "mine"}, credential_version=2,
    )  # fmt: skip
    key = env.service.agent_key("sales", 1, config, {"shop": mine.id})
    assert key is not None and key.kind == "override"
    rendered = env.service.load(key, ADAM, "r1")
    docs = {d["name"]: d for d in yaml.safe_load_all(rendered.config) if d}
    assert set(docs) >= {"shop", "shop__free", "top_customers", "execute_sql"}
    assert docs["execute_sql"]["source"] == "shop__free"
    for name in ("shop", "shop__free"):
        assert docs[name]["user"] == "member"
        assert docs[name]["queryParams"]["default_transaction_read_only"] == "on"
    assert rendered.env == {"IXS0_SHOP_PASSWORD": "mine"}
    assert rendered.audit["shop"].connection == "my_shop"
    assert env.connections.revealed[0]["via"] == "override"


def test_load_checks_every_row_before_it_reveals(env, monkeypatch) -> None:
    from connections.service import OwnerDisabled

    shop, key = _load_env(env, monkeypatch)
    shop.owner_disabled = True
    with pytest.raises(OwnerDisabled):
        env.service.load(key, ADAM)
    shop.owner_disabled, shop.credential_version = False, 4
    with pytest.raises(LookupError, match="changed"):
        env.service.load(key, ADAM)
    assert env.connections.revealed == []


@pytest.mark.parametrize(
    "cloud",
    [
        {"type": "bigquery", "config": {"project": "acmedev-project"}},
        {
            "type": "redis",
            "config": {"address": ["203.0.113.10:6379"], "useGCPIAM": True},
        },
    ],
)
def test_load_refuses_a_cloud_identity_row_whose_owner_is_not_an_admin(
    env, monkeypatch, cloud: dict[str, Any]
) -> None:
    """A personal or agent-owned connection that signs in as the instance's
    cloud identity runs only while its owner is an admin: one stored before
    the rule, or by an admin since made a member, starts no process."""
    from connections.service import OwnerNotAdmin

    admins: set[str] = set()
    monkeypatch.setattr(sources_mod, "owner_is_admin", lambda owner: owner in admins)
    shop, key = _load_env(env, monkeypatch)
    shop.type, shop.config = cloud["type"], cloud["config"]
    with pytest.raises(OwnerNotAdmin, match="adam is not an admin"):
        env.service.load(key, ADAM)
    assert env.connections.revealed == []
    admins.add("adam")
    env.service.load(key, ADAM)
    admins.clear()
    shop.scope = "instance"
    env.service.load(key, ADAM)


def test_load_refuses_a_version_without_toolbox_sources(env, monkeypatch) -> None:
    import db.session

    monkeypatch.setattr(
        db.session,
        "get_postgres_db",
        lambda: SimpleNamespace(get_config=lambda *a, **k: {"config": {}}),
    )
    key = toolbox_service.ProcessKey("agent", "sales", 2, ())
    with pytest.raises(LookupError, match="no Toolbox source"):
        env.service.load(key, ADAM)


def test_an_explore_process_gets_the_types_explore_tools(env) -> None:
    shop = env.connections.add(
        name="shop", config={k: v for k, v in PG.items() if k != "type"},
        secrets={"SHOP_PASSWORD": "pw"}, scope="instance",
    )  # fmt: skip
    rendered = env.service.load(env.service.explore_key(shop), ADAM)
    names = [
        line.split(": ")[1]
        for line in rendered.config.splitlines()
        if line.startswith("name: ")
    ]
    assert sorted(n for n in names if n not in ("explore", "explore__free")) == [
        "execute_sql",
        "list_schemas",
        "list_tables",
    ]
    # Free-form SQL runs on its own copy of the source (toolbox.render).
    docs = {d["name"]: d for d in yaml.safe_load_all(rendered.config) if d}
    assert docs["execute_sql"]["source"] == "explore__free"
    assert docs["list_tables"]["source"] == "explore"
    assert env.connections.revealed[0]["via"] == "explore"


def test_forget_removes_connections_secrets_and_drains(env) -> None:
    secret_id = uuid4()
    env.rows["shop"] = _row("shop", PG, {"SHOP_PASSWORD": secret_id})
    env.service.forget("sales")
    assert env.connections.removed == [("sales", None)]
    assert env.vault.deleted == [secret_id]
    assert env.supervisor.restarted == ["sales"]


def test_views_show_sources_without_secret_values(env) -> None:
    bundle = _bundle({"shop": PG, "prod": IBMI})
    compiled = compile_bundle(bundle)
    shop_conn = env.connections.add(
        name="sales.shop", agent_id="sales",
        config={k: v for k, v in PG.items() if k != "type"},
        secrets={"SHOP_PASSWORD": "x"},
    )  # fmt: skip
    prod_conn = env.connections.add(name="sales.prod", type="ibmi", agent_id="sales")
    env.rows["shop"] = SourceRow(
        "sales", "shop", "postgres", {}, {}, shop_conn.id, access="read_only"
    )
    env.rows["prod"] = SourceRow(
        "sales", "prod", "ibmi", {}, {}, prod_conn.id, access="read_only"
    )
    views = {
        v.name: v
        for v in env.service.views_of({"sales": compiled.config}, ADAM)["sales"]
    }
    shop, prod = views["shop"], views["prod"]
    assert (shop.engine, shop.access, shop.state, shop.processes) == (
        "toolbox",
        "read_only",
        "stopped",
        0,
    )
    assert shop.connection is not None and shop.connection.agent_owned
    assert prod.connection is not None and prod.connection.name == "sales.prod"
    assert (prod.engine, prod.state) == ("ibmi", "ready")
    # The document with its references as text, and the names it references.
    assert shop.document is not None
    assert shop.document["password"] == PG["password"]
    assert shop.secrets == ["SHOP_PASSWORD"]
    assert prod.tools and all(t.description for t in prod.tools)
    # Another member may not read adam's agent-owned connection.
    other = Principal(uuid4(), "devuser", "member", False)
    hidden = env.service.views_of({"sales": compiled.config}, other)["sales"]
    assert all(v.document is None and v.secrets is None for v in hidden)
    assert env.service.views_of({"v2": {"metadata": {}}}, ADAM) == {}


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
    assert env.validated[-1]["env"] == {"IXS0_SHOP_PASSWORD": "admin-pw"}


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


def test_cloud_identity_types_are_known_source_types() -> None:
    from toolbox.render import CLOUD_IDENTITY_TYPES, SOURCE_TYPES

    assert CLOUD_IDENTITY_TYPES <= SOURCE_TYPES
    assert not CLOUD_IDENTITY_TYPES & {"sqlite", "postgres", "mysql", "snowflake"}


@pytest.mark.parametrize(
    "type_", sorted(__import__("toolbox.render").render.CLOUD_IDENTITY_TYPES)
)
def test_cloud_identity_sources_are_for_admins(env, type_: str) -> None:
    """A member may not declare a type that signs in as the instance's own
    cloud identity, whatever login the document names; an admin may, on a
    personal or an instance connection."""
    from sources.service import check_document

    doc = {"type": type_, "project": "acmedev-project", "user": "${U}"}
    with pytest.raises(ApiError) as caught:
        check_document(type_, doc, ADAM, "personal", where="sources.gcp")
    assert (caught.value.status_code, caught.value.error_id) == (
        403,
        "source_admin_only",
    )
    assert caught.value.detail == (
        f"sources.gcp: only an admin may declare a {type_} source. This type "
        "signs in as the instance's own cloud identity, not as a login the "
        "source names."
    )
    check_document(type_, doc, ROOT, "personal", where="sources.gcp")
    check_document(type_, doc, ROOT, "instance", where="sources.gcp")


@pytest.mark.parametrize("type_", ["redis", "valkey"])
@pytest.mark.parametrize("on", [True, "true", "${IAM}"])
def test_gcp_iam_on_redis_and_valkey_is_for_admins(env, type_: str, on: Any) -> None:
    """useGCPIAM makes the redis and valkey drivers send the instance's
    Google access token as the AUTH password to the document's address, so
    any value but false is an admin's, a reference and another key case
    included."""
    from sources.service import check_document
    from toolbox.render import cloud_identity

    plain = {"type": type_, "address": ["203.0.113.10:6379"]}
    assert cloud_identity(type_, plain) is None
    assert cloud_identity(type_, {**plain, "useGCPIAM": False}) is None
    assert cloud_identity(type_, {**plain, "useGCPIAM": None}) is None
    for key in ("useGCPIAM", "usegcpiam"):
        doc = {**plain, key: on}
        with pytest.raises(ApiError) as caught:
            check_document(type_, doc, ADAM, "personal", where="sources.cache")
        assert (caught.value.status_code, caught.value.error_id) == (
            403,
            "source_admin_only",
        )
        assert caught.value.detail == (
            f"sources.cache: only an admin may declare a {type_} source with "
            "useGCPIAM. It signs in as the instance's own cloud identity, not "
            "as a login the source names."
        )
        check_document(type_, doc, ROOT, "personal", where="sources.cache")
    check_document(type_, plain, ADAM, "personal", where="sources.cache")


def test_an_inline_redis_source_with_gcp_iam_is_for_admins(env) -> None:
    from sources.service import check_applier

    bundle = _bundle(
        {
            "cache": {
                "type": "redis",
                "address": ["203.0.113.10:6379"],
                "useGCPIAM": True,
            }
        }
    )
    compiled = compile_bundle(bundle)
    with pytest.raises(ApiError) as caught:
        check_applier(compiled, ADAM)
    assert caught.value.error_id == "source_admin_only"
    check_applier(compiled, ROOT)


def test_an_inline_cloud_identity_source_is_for_admins(env) -> None:
    from sources.service import check_applier

    bundle = _bundle({"gcp": {"type": "bigquery", "project": "acmedev-project"}})
    compiled = compile_bundle(bundle)
    with pytest.raises(ApiError) as caught:
        check_applier(compiled, ADAM)
    assert caught.value.error_id == "source_admin_only"
    check_applier(compiled, ROOT)


_GATEWAY = "is the container host's gateway, which reaches this instance's own services"


@pytest.mark.parametrize(
    "host",
    [
        "host.docker.internal",
        "HOST.CONTAINERS.INTERNAL.",
        "gateway.docker.internal",
        "10.89.30.1",  # the default route's gateway
        "::ffff:10.89.30.1",
    ],
)
def test_the_container_hosts_gateway_is_refused(
    env, monkeypatch, tmp_path, host: str
) -> None:
    """A member's source, and an instance connection, may not reach the
    container host's gateway, by name or by address; an admin's personal
    source may."""
    import toolkits.ssrf as ssrf
    from sources.service import check_document

    route = tmp_path / "route"
    route.write_text(
        "Iface\tDestination\tGateway\tFlags\neth0\t00000000\t011E590A\t0003\n"
    )
    monkeypatch.setattr(ssrf, "ROUTE_FILE", route)
    doc = {**PG, "host": host}
    for who, scope in ((ADAM, "personal"), (ROOT, "instance")):
        with pytest.raises(ApiError) as caught:
            check_document("postgres", doc, who, scope, where="sources.shop")
        assert caught.value.status_code == 400
        assert caught.value.error_id == "source_host_refused"
        assert _GATEWAY in caught.value.detail
    check_document("postgres", doc, ROOT, "personal", where="sources.shop")


def test_the_gateway_names_addresses_are_the_gateway(monkeypatch, tmp_path) -> None:
    """The addresses Docker and Podman give the host's names count as the
    gateway, and as this stack's own, beside the default route's."""
    import ipaddress
    import socket

    import toolkits.ssrf as ssrf

    route = tmp_path / "route"
    route.write_text(
        "Iface\tDestination\tGateway\tFlags\neth0\t00000000\t011E590A\t0003\n"
    )
    monkeypatch.setattr(ssrf, "ROUTE_FILE", route)
    table = {"host.containers.internal": "192.168.127.254"}

    def getaddrinfo(host: str, port: Any, *args: Any, **kwargs: Any) -> Any:
        if host not in table:
            raise socket.gaierror(socket.EAI_NONAME, "no such host")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (table[host], 0))]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    gateway = {ipaddress.ip_address(a) for a in ("192.168.127.254", "10.89.30.1")}
    assert sources_mod._gateway_addresses() == gateway
    assert gateway <= sources_mod._stack_addresses()
    assert sources_mod._host_refusal("192.168.127.254", "adam") == _GATEWAY


@pytest.mark.parametrize("field", ["tnsAlias", "tnsAdmin", "walletLocation"])
def test_oracle_fields_that_connect_unchecked_are_for_admins(env, field: str) -> None:
    """Their presence alone is refused for a member and on an instance
    connection, whatever they hold."""
    from sources.service import check_document

    doc = {"type": "oracle", "user": "reader", "password": "${P}", field: "x"}
    for who, scope in ((ADAM, "personal"), (ROOT, "instance")):
        with pytest.raises(ApiError) as caught:
            check_document("oracle", doc, who, scope, where="sources.erp")
        assert (caught.value.status_code, caught.value.error_id) == (
            400,
            "source_host_refused",
        )
        assert caught.value.detail == (
            f"sources.erp.{field}: names where the source connects, or reads a "
            "file of the instance, which Ixora cannot check"
            + (
                "; an instance connection may not set it."
                if scope == "instance"
                else "; only an admin may set it."
            )
        )
    check_document("oracle", doc, ROOT, "personal", where="sources.erp")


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


# -- named sources (phase 2, S2) --------------------------------------------


def _named(env, name: str, **fields: Any) -> Any:
    """A stored Toolbox connection someone added, named ``name``."""
    return env.connections.add(
        name=name,
        config={k: v for k, v in PG.items() if k != "type"} | fields.pop("config", {}),
        secrets=fields.pop("secrets", {"SHOP_PASSWORD": f"{name}-pw"}),
        **fields,
    )


def _compiled(env, sources: dict[str, Any], **extra: Any) -> tuple[Any, Bundle]:
    bundle = _bundle(sources, **extra)
    return compile_bundle(bundle, principal=ADAM), bundle


def test_a_named_source_records_its_connection(env) -> None:
    crm = _named(env, "crm_ro", scope="instance", owner="admin")
    compiled, _ = _compiled(env, {"crm": {"type": "postgres", "connection": "crm_ro"}})
    assert compiled.definition["sources"]["crm"] == {
        "type": "postgres",
        "connection": "crm_ro",
        "connection_id": str(crm.id),
        "scope": "instance",
        "owner": "admin",
        "access": "read_only",
    }
    dependencies = compiled.config["dependencies"]
    assert dependencies["sources"] == {
        "crm": {
            "type": "postgres",
            "connection": str(crm.id),
            "inline": False,
            "access": "read_only",
        }
    }
    assert dependencies["toolbox"]["sources"]["crm"] == {
        "type": "postgres",
        "connection": str(crm.id),
    }


def test_a_v3_manifest_without_sources_records_none(env) -> None:
    from toolbox.runtime import needs_apply

    compiled, _ = _compiled(env, {})
    assert compiled.config["dependencies"]["sources"] == {}
    assert "toolbox" not in compiled.config["dependencies"]
    assert needs_apply(compiled.config) is False
    stale = copy.deepcopy(compiled.config)
    del stale["dependencies"]["sources"]
    assert needs_apply(stale) is True


@pytest.mark.parametrize(
    ("source", "connection", "error_id"),
    [
        ({"type": "mysql"}, {}, "source_type_mismatch"),
        ({"type": "postgres", "access": "read_write"}, {}, "source_access_widened"),
        ({"type": "postgres"}, {"name": "other"}, "source_connection_not_found"),
    ],
)
def test_a_named_source_is_refused(
    env, source: dict[str, Any], connection: dict[str, Any], error_id: str
) -> None:
    _named(env, connection.get("name", "crm_ro"))
    with pytest.raises(ApiError) as caught:
        _compiled(env, {"crm": {**source, "connection": "crm_ro"}})
    assert (caught.value.status_code, caught.value.error_id) == (400, error_id)


def test_read_write_beside_a_read_write_connection_is_kept(env) -> None:
    _named(env, "crm_rw", access="read_write")
    compiled, _ = _compiled(
        env,
        {"crm": {"type": "postgres", "connection": "crm_rw", "access": "read_write"}},
    )
    assert compiled.config["dependencies"]["sources"]["crm"]["access"] == "read_write"
    # Without access the source takes the connection's.
    compiled, _ = _compiled(env, {"crm": {"type": "postgres", "connection": "crm_rw"}})
    assert compiled.v3.sources["crm"].access == "read_write"


def test_a_named_source_takes_only_type_connection_and_access(env) -> None:
    from app.manifest.schema import ManifestError

    _named(env, "crm_ro")
    with pytest.raises(ManifestError, match="host"):
        _compiled(
            env, {"crm": {"type": "postgres", "connection": "crm_ro", "host": "h"}}
        )


def test_remap_names_a_connection_for_a_source(env) -> None:
    crm = _named(env, "crm_ro")
    compiled, _ = _compiled(env, {"shop": PG}, connections={"shop": "crm_ro"})
    assert compiled.config["dependencies"]["sources"]["shop"]["connection"] == str(
        crm.id
    )
    assert compiled.v3.secrets == []
    with pytest.raises(ApiError) as caught:
        _compiled(env, {"shop": PG}, connections={"nope": "crm_ro"})
    assert (caught.value.status_code, caught.value.error_id) == (
        400,
        "remap_unknown_source",
    )


def test_moving_a_source_to_another_connection_of_that_name_changes_the_digest(
    env,
) -> None:
    first = _named(env, "crm_ro")
    before, _ = _compiled(env, {"crm": {"type": "postgres", "connection": "crm_ro"}})
    env.connections.known.pop(first.id)
    _named(env, "crm_ro")
    after, _ = _compiled(env, {"crm": {"type": "postgres", "connection": "crm_ro"}})
    assert before.digest != after.digest


def test_two_sources_keep_their_own_password(env) -> None:
    """Two named connections that both reference ``${PASSWORD}`` load into one
    child under their own names, with their own values."""
    _named(env, "a", config={"password": "${PASSWORD}"}, secrets={"PASSWORD": "pa"})
    _named(env, "b", config={"password": "${PASSWORD}"}, secrets={"PASSWORD": "pb"})
    compiled, bundle = _compiled(
        env,
        {
            "one": {"type": "postgres", "connection": "a"},
            "two": {"type": "postgres", "connection": "b"},
        },
    )
    env.service.prepare(compiled, bundle, ADAM)
    [validated] = env.validated
    assert validated["env"] == {"IXS0_PASSWORD": "pa", "IXS1_PASSWORD": "pb"}
    assert validated["sources"]["one"]["password"] == "${IXS0_PASSWORD}"
    assert validated["sources"]["two"]["password"] == "${IXS1_PASSWORD}"


def test_child_names_never_collide() -> None:
    from sources.service import child_env_names, original_names

    sources = {
        "crm": {"type": "postgres", "password": "${RO_PASSWORD}"},
        "crm_ro": {"type": "postgres", "password": "${PASSWORD}"},
    }
    values = {
        "crm": {"RO_PASSWORD": SecretStr("one")},
        "crm_ro": {"PASSWORD": SecretStr("two")},
    }
    rendered, env = child_env_names(sources, values)
    assert env == {"IXS0_RO_PASSWORD": "one", "IXS1_PASSWORD": "two"}
    assert rendered["crm_ro"]["password"] == "${IXS1_PASSWORD}"
    assert original_names("${IXS1_PASSWORD} is not set") == "${PASSWORD} is not set"


def test_a_named_source_lends_the_appliers_personal_connection(env) -> None:
    from sources.service import lends_of, refuse_unconfirmed

    mine = _named(env, "mine")
    _named(env, "shared", scope="instance", owner="admin")
    compiled, _ = _compiled(
        env,
        {
            "crm": {"type": "postgres", "connection": "mine"},
            "inv": {"type": "postgres", "connection": "shared"},
        },
    )
    lends = lends_of(compiled, {})
    assert [(lend.source, lend.connection_id) for lend in lends] == [
        ("crm", str(mine.id))
    ]
    assert lends[0].runners == (
        "everyone with agents:sales:run, directly or through a team"
    )
    with pytest.raises(ApiError) as caught:
        refuse_unconfirmed("sales", lends, [])
    assert (caught.value.status_code, caught.value.error_id) == (
        409,
        "lend_confirmation_required",
    )
    assert caught.value.detail == (
        "Applying sales makes your personal connection mine usable by everyone "
        "who may run the agent, directly or through a team or workflow."
    )
    refuse_unconfirmed("sales", lends, [str(mine.id)])
    # A connection the agent holds now is not lent again.
    held = {
        "crm": SourceRow("sales", "crm", "postgres", {}, {}, mine.id, agent_owned=False)
    }
    assert lends_of(compiled, held) == []


def test_an_inline_source_that_becomes_named_loses_its_connection(env) -> None:
    secret_id = uuid4()
    env.vault.values[secret_id] = "pw"
    env.rows["shop"] = _row(
        "shop", {**PG, "access": "read_only"}, {"SHOP_PASSWORD": secret_id}
    )
    crm = _named(env, "crm_ro")
    compiled, bundle = _compiled(env, {"shop": PG}, connections={"shop": "crm_ro"})
    prepared = env.service.prepare(compiled, bundle, ADAM)
    [result] = env.service.store(compiled, prepared, ADAM)
    assert (result.status, result.connection.id) == ("updated", str(crm.id))
    assert result.connection.agent_owned is False
    # The row points at crm_ro first, then the agent-owned connection goes,
    # and the name only it held.
    assert env.upserts == ["shop"]
    assert env.connections.removed == [("sales", "shop")]
    assert env.connections.stored == []
    assert env.vault.deleted == [secret_id]
    assert env.vault.puts == []


def test_a_named_source_that_becomes_inline_gets_a_connection(env) -> None:
    crm = _named(env, "crm_ro")
    env.rows["shop"] = SourceRow(
        "sales", "shop", "postgres", {}, {}, crm.id, agent_owned=False
    )
    compiled, bundle = _compiled(env, {"shop": PG}, secrets={"SHOP_PASSWORD": "pw"})
    prepared = env.service.prepare(compiled, bundle, ADAM)
    prepared.fill(compiled)
    [result] = env.service.store(compiled, prepared, ADAM)
    [stored] = env.connections.stored
    assert stored["connection_id"] == prepared.ids["shop"]
    assert result.connection.agent_owned is True
    assert compiled.config["dependencies"]["sources"]["shop"] == {
        "type": "postgres",
        "connection": str(prepared.ids["shop"]),
        "inline": True,
        "access": "read_only",
    }
    assert env.connections.removed == []  # crm_ro stays


def test_a_dropped_named_source_keeps_its_connection(env) -> None:
    crm = _named(env, "crm_ro")
    env.rows["crm"] = SourceRow(
        "sales", "crm", "postgres", {}, {"SHOP_PASSWORD": uuid4()}, crm.id,
        agent_owned=False,
    )  # fmt: skip
    compiled, bundle = _compiled(env, {})
    prepared = env.service.prepare(compiled, bundle, ADAM)
    [result] = env.service.store(compiled, prepared, ADAM)
    assert result.status == "removed"
    assert env.dropped == ["crm"] and env.connections.removed == []
    # A named connection's secrets are never the agent's.
    assert env.vault.deleted == []
    env.service.forget("sales")
    assert env.vault.deleted == []


def test_a_named_ibmi_source_signs_on_and_records_its_connection(env) -> None:
    prod = env.connections.add(name="prod_ro", type="ibmi", scope="instance")
    compiled, bundle = _compiled(
        env, {"prod": {"type": "ibmi", "connection": "prod_ro"}}
    )
    prepared = env.service.prepare(compiled, bundle, ADAM)
    assert env.connections.checked == [prod.id]
    assert env.connections.puts == []  # no agent-owned connection
    [result] = env.service.store(compiled, prepared, ADAM)
    assert result.enforced_by == "statement_gate"
    assert result.connection is not None and result.connection.id == str(prod.id)


def test_an_inline_ibmi_source_applied_again_without_its_secret_is_unchanged(
    env,
) -> None:
    secret_id = uuid4()
    env.vault.values[secret_id] = "ibm"
    first, _ = _compiled(env, {"prod": IBMI}, pins={"prod": PIN})
    doc = first.v3.sources["prod"].document
    env.rows["prod"] = _row("prod", doc, {"PROD_PASSWORD": secret_id})
    env.connections.current = {
        "prod": SimpleNamespace(
            id=uuid4(), host="ibmi.example.com", port=8076, tls_fingerprint=PIN
        )
    }
    env.connections.status = "unchanged"
    compiled, bundle = _compiled(env, {"prod": IBMI})
    prepared = env.service.prepare(compiled, bundle, ADAM)
    [result] = env.service.store(compiled, prepared, ADAM)
    assert result.status == "unchanged"
    # And a rollback to a version with the same inline document passes.
    env.rows["prod"] = SourceRow(
        "sales", "prod", "ibmi", doc, {"PROD_PASSWORD": secret_id},
        prepared.ids["prod"], agent_owned=True,
    )  # fmt: skip
    prepared.fill(compiled)
    env.service.rollback_check(ADAM, "sales", compiled.config, compiled.config, [])


def _version(env, sources: dict[str, Any], **extra: Any) -> dict[str, Any]:
    compiled, _ = _compiled(env, sources, **extra)
    for name, entry in compiled.config["dependencies"]["sources"].items():
        if entry["inline"]:
            entry["connection"] = str(uuid4())
    return compiled.config


def test_rollback_rules(env) -> None:
    """Rules 2 to 4: a named connection still exists with its type; an inline
    source is the current one; another person's personal connection the
    agent does not hold is refused, the caller's own is lent once confirmed."""
    other = Principal(uuid4(), "devuser", "member", False)
    mine = _named(env, "mine")
    shared = _named(env, "shared", scope="instance", owner="admin")
    target = _version(env, {"crm": {"type": "postgres", "connection": "mine"}})
    now = _version(env, {"crm": {"type": "postgres", "connection": "shared"}})
    env.rows["crm"] = SourceRow(
        "sales", "crm", "postgres", {}, {}, shared.id, agent_owned=False
    )
    with pytest.raises(ApiError) as caught:
        env.service.rollback_check(other, "sales", target, now, [])
    assert (caught.value.status_code, caught.value.error_id) == (
        403,
        "connection_not_owned",
    )
    with pytest.raises(ApiError) as caught:
        env.service.rollback_check(ADAM, "sales", target, now, [])
    assert caught.value.error_id == "lend_confirmation_required"
    env.service.rollback_check(ADAM, "sales", target, now, [str(mine.id)])
    # Rule 2: the connection is gone, or is of another type now.
    env.connections.known.pop(mine.id)
    with pytest.raises(ApiError) as caught:
        env.service.rollback_check(ADAM, "sales", target, now, [str(mine.id)])
    assert (caught.value.status_code, caught.value.error_id) == (409, "sources_changed")
    assert "crm" in caught.value.detail and "Apply the manifest again" in (
        caught.value.detail
    )
    shared.type = "mysql"
    with pytest.raises(ApiError) as caught:
        env.service.rollback_check(ADAM, "sales", now, now, [])
    assert caught.value.error_id == "sources_changed"
    # Rule 3: an inline source whose document differs from the current one.
    old = _version(env, {"shop": {**PG, "host": "old.example.com"}})
    new = _version(env, {"shop": PG})
    env.rows["shop"] = _row("shop", PG, {})
    with pytest.raises(ApiError) as caught:
        env.service.rollback_check(ADAM, "sales", old, new, [])
    assert caught.value.error_id == "sources_changed"


@pytest.mark.parametrize(
    "params",
    [
        [["host", "agentos-db"]],  # a list of pairs, which dict() would accept
        "host=agentos-db",
        {"sslmode": 1},
    ],
)
def test_query_params_that_are_not_a_mapping_of_strings_are_refused(
    env, params: Any
) -> None:
    """A list of pairs would pass the host check, which reads a mapping,
    and reach Toolbox as a mapping; a string would crash the renderer."""
    from app.manifest.schema import ManifestError
    from sources.service import _targets

    with pytest.raises(ManifestError, match="shop.queryParams: must be a mapping"):
        compile_bundle(_bundle({"shop": {**PG, "queryParams": params}}))
    with pytest.raises(InvalidConnection, match="queryParams: must be a mapping"):
        ConnectionsService._normalized({**PG, "queryParams": params})
    if not isinstance(params, dict):
        with pytest.raises(ApiError) as refused:
            _targets({**PG, "queryParams": params})
        assert refused.value.error_id == "source_host_refused"


@pytest.mark.parametrize(
    "source",
    [
        {"type": "cassandra", "hosts": ["127.0.0.1"]},
        {"type": "scylladb", "hosts": ["db.example.com", "agentos-db"]},
        {"type": "dgraph", "dgraphUrl": "http://127.0.0.1:8080"},
        {"type": "couchbase", "connectionString": "couchbase://agentos-db"},
    ],
)
def test_every_host_field_of_a_source_is_checked(env, source: dict[str, Any]) -> None:
    from sources.service import check_document

    with pytest.raises(ApiError) as caught:
        check_document(source["type"], source, ADAM, "personal")
    assert caught.value.error_id == "source_host_refused"


def test_the_host_refusal_names_the_rule_of_the_scope(env) -> None:
    from sources.service import check_document

    doc = {**PG, "host": "agentos-db"}
    with pytest.raises(ApiError) as instance:
        check_document("postgres", doc, ROOT, "instance")
    assert instance.value.detail.endswith(
        "; an instance connection may not connect there."
    )
    assert "only an admin" not in instance.value.detail
    with pytest.raises(ApiError) as personal:
        check_document("postgres", doc, ADAM, "personal")
    assert personal.value.detail.endswith("; only an admin may declare a source there.")


def test_a_non_owner_sees_no_literal_query_value(env) -> None:
    from sources.service import masked_config

    masked = masked_config(
        {
            "type": "http",
            "baseUrl": "https://api.example.com/v1?sig=SIGSECRET&ref=${REF}&x",
            "queryParams": {"code": "CODESECRET", "key2": "${API_KEY}"},
        }
    )
    assert masked["baseUrl"] == "https://api.example.com/v1?sig=***&ref=${REF}&x"
    assert masked["queryParams"] == {"code": "***", "key2": "${API_KEY}"}
    # A SQL driver's options stay readable; only credential keys are masked.
    sql = masked_config({**PG, "queryParams": {"sslmode": "disable", "sig": "s"}})
    assert sql["queryParams"] == {"sslmode": "disable", "sig": "s"}
    assert "SECRET" not in str(masked)


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (
            {**PG, "queryParams": {"default_transaction_read_only": "off"}},
            "queryParams.default_transaction_read_only: access: read_only sets",
        ),
        (
            {**PG, "queryParams": {"DEFAULT_TRANSACTION_READ_ONLY": "0"}},
            "queryParams.DEFAULT_TRANSACTION_READ_ONLY: access: read_only sets",
        ),
        (
            {**PG, "queryParams": {"options": "-c default_transaction_read_only=off"}},
            "queryParams.options: access: read_only sets",
        ),
        (
            {
                "type": "mysql",
                "host": "db.example.com",
                "user": "u",
                "password": "${P}",
                "queryParams": {"transaction_read_only": "0"},
            },
            "queryParams.transaction_read_only: access: read_only sets",
        ),  # fmt: skip
        (
            {"type": "sqlite", "database": "/tmp/a.db?mode=rwc"},
            "database: access: read_only opens the file with mode=ro",
        ),
    ],
)
def test_a_document_may_not_undo_the_bounds_ixora_writes(
    env, source: dict[str, Any], message: str
) -> None:
    from app.manifest.v3 import source_document
    from app.manifest.schema import ManifestError

    with pytest.raises(ManifestError, match=message):
        source_document("sources.shop", source)
    with pytest.raises(InvalidConnection):
        ConnectionsService._normalized(source)
    # The values that agree with the bounds are accepted.
    source_document(
        "sources.shop",
        {**PG, "queryParams": {"default_transaction_read_only": "on",
                               "pool_max_conns": "2"}},
    )  # fmt: skip


def test_an_inline_source_is_a_sign_on_of_its_applier(env, monkeypatch) -> None:
    """Apply's load of an inline Toolbox source is held and counted as a
    connection's sign-on: once ADAM's rejections reach the limit, apply is
    429 rate_limited before Toolbox is asked again."""
    from connections.service import SIGN_ON_REJECTIONS

    tries: list[int] = []

    def rejected(*_: Any) -> None:
        tries.append(1)
        raise toolbox_service.ToolboxRejected("password authentication failed")

    monkeypatch.setattr(toolbox_service, "validate", rejected)
    bundle = _bundle({"shop": PG}, secrets={"SHOP_PASSWORD": "wrong"})
    for _ in range(SIGN_ON_REJECTIONS):
        with pytest.raises(ApiError) as caught:
            env.service.prepare(compile_bundle(bundle), bundle, ADAM)
        assert caught.value.error_id == "toolbox_rejected"
    with pytest.raises(ApiError) as caught:
        env.service.prepare(compile_bundle(bundle), bundle, ADAM)
    assert (caught.value.status_code, caught.value.error_id) == (429, "rate_limited")
    assert len(tries) == SIGN_ON_REJECTIONS


def test_a_document_toolbox_cannot_parse_is_not_a_rejected_sign_on(
    monkeypatch,
) -> None:
    """A typo reaches no database: Toolbox's parse error, and the missing
    SQLite file, never count toward the limit; a refused login does."""
    from connections.service import SIGN_ON_REJECTIONS, ConnectionsService

    monkeypatch.setattr(toolbox_service, "available", lambda: True)
    service = ConnectionsService()
    parse = (
        "unable to parse config file at the source document: error unmarshaling "
        'source: unable to parse source "shop" as "postgres": unknown field "databse"'
    )

    def parse_error() -> None:
        raise toolbox_service.ToolboxParseError(parse)

    def as_api_error() -> None:
        try:
            parse_error()
        except toolbox_service.ToolboxParseError:
            raise ApiError(422, "toolbox_rejected", parse) from None

    for raises, kind in (
        (parse_error, toolbox_service.ToolboxParseError),
        (as_api_error, ApiError),
    ):
        for _ in range(SIGN_ON_REJECTIONS + 1):
            with pytest.raises(kind):
                with service.toolbox_sign_on(ADAM):
                    raises()
    for _ in range(SIGN_ON_REJECTIONS + 1):
        with pytest.raises(ApiError) as missing:
            service._toolbox_sign_on(
                ADAM,
                "lite",
                "sqlite",
                {"database": "/nonexistent/x.db"},
                "read_write",
                {},
            )
        assert missing.value.error_id == "toolbox_rejected"
    assert not service._rejections.full(str(ADAM.id))

    for _ in range(SIGN_ON_REJECTIONS):
        with pytest.raises(ApiError):
            with service.toolbox_sign_on(ADAM):
                raise ApiError(
                    422, "toolbox_rejected", "password authentication failed"
                )
    with pytest.raises(Exception) as throttled:
        with service.toolbox_sign_on(ADAM):
            pass
    assert type(throttled.value).__name__ == "SignOnThrottled"


@pytest.mark.parametrize("wrapped", [False, True])
def test_a_rejection_whose_text_says_parse_still_counts(monkeypatch, wrapped) -> None:
    """Only a ToolboxParseError is exempt, whatever a rejection's text says:
    a source can echo text (a database name) that starts like a parse error."""
    from connections.service import SIGN_ON_REJECTIONS, ConnectionsService

    service = ConnectionsService()
    forged = "unable to parse`: 203.0.113.10:5432: password authentication failed"

    def rejected() -> None:
        if not wrapped:
            raise toolbox_service.ToolboxRejected(forged)
        try:
            raise toolbox_service.ToolboxRejected(forged)
        except toolbox_service.ToolboxRejected:
            raise ApiError(422, "toolbox_rejected", forged) from None

    for _ in range(SIGN_ON_REJECTIONS):
        with pytest.raises(Exception):
            with service.toolbox_sign_on(ADAM):
                rejected()
    with pytest.raises(Exception) as throttled:
        with service.toolbox_sign_on(ADAM):
            pass
    assert type(throttled.value).__name__ == "SignOnThrottled"


def test_a_tool_error_at_apply_is_not_a_rejected_sign_on(env, monkeypatch) -> None:
    """Only the inline sources' sign-on counts: an author whose tool
    definition Toolbox rejects keeps getting toolbox_rejected, never 429."""
    from connections.service import SIGN_ON_REJECTIONS

    def tool_error(sources: Any, tools: Any, prebuilt: Any, env_: Any) -> None:
        if tools:
            raise toolbox_service.ToolboxRejected('column "nope" does not exist')

    monkeypatch.setattr(toolbox_service, "validate", tool_error)
    bundle = _bundle({"shop": PG}, secrets={"SHOP_PASSWORD": "pw"})
    for _ in range(SIGN_ON_REJECTIONS + 2):
        with pytest.raises(ApiError) as caught:
            env.service.prepare(compile_bundle(bundle), bundle, ADAM)
        assert caught.value.error_id == "toolbox_rejected"
    assert not env.connections.signing._rejections.full(str(ADAM.id))


def test_a_named_sources_rejection_is_not_charged_to_the_applier(
    env, monkeypatch
) -> None:
    """A named source's stored credentials are not the applier's: Toolbox
    rejecting it beside an inline source is not one of their sign-ons."""
    from connections.service import SIGN_ON_REJECTIONS

    _named(env, "crm_ro", scope="instance", owner="admin")

    def named_rejected(sources: Any, tools: Any, prebuilt: Any, env_: Any) -> None:
        if "crm" in sources:
            raise toolbox_service.ToolboxRejected("password authentication failed")

    monkeypatch.setattr(toolbox_service, "validate", named_rejected)
    compiled, bundle = _compiled(
        env,
        {"shop": PG, "crm": {"type": "postgres", "connection": "crm_ro"}},
        secrets={"SHOP_PASSWORD": "pw"},
    )
    for _ in range(SIGN_ON_REJECTIONS + 1):
        with pytest.raises(ApiError) as caught:
            env.service.prepare(compiled, bundle, ADAM)
        assert caught.value.error_id == "toolbox_rejected"
    assert not env.connections.signing._rejections.full(str(ADAM.id))


def test_a_check_of_an_inline_source_is_a_sign_on_of_its_caller(
    env, monkeypatch
) -> None:
    from connections.service import SIGN_ON_REJECTIONS

    for _ in range(SIGN_ON_REJECTIONS):
        env.connections.signing._rejections.check(str(ADAM.id))
    calls: list[int] = []
    monkeypatch.setattr(toolbox_service, "validate", lambda *_: calls.append(1))
    bundle = _bundle({"shop": PG}, secrets={"SHOP_PASSWORD": "pw"})
    compiled = compile_bundle(bundle)
    monkeypatch.setattr(
        env.service,
        "_documents",
        lambda agent_id, alone, purpose, principal: ({}, {}),
    )
    monkeypatch.setattr(
        env.service,
        "views_of",
        lambda configs, principal: {
            "sales": [SimpleNamespace(name="shop", model_dump=lambda: {})]
        },
    )
    monkeypatch.setattr(sources_mod, "SourceCheck", lambda **kw: SimpleNamespace(**kw))
    [check] = env.service.check(ADAM, "sales", compiled.config)
    assert not check.ok
    assert "of your sign-ons were rejected" in check.detail
    assert calls == []


def test_the_credential_rule_looks_at_the_value() -> None:
    """A boolean, or the text true or false, is never a credential (the
    vendored looker.yaml writes use_client_oauth as text); a number at a
    credential key, or under another type's queryParams, is one."""
    from app.manifest.v3 import credential_literals
    from sources.service import masked_config

    assert credential_literals({"type": "looker", "use_client_oauth": "false"}) == []
    assert credential_literals({"type": "looker", "useClientOAuth": True}) == []
    assert credential_literals({"type": "elasticsearch", "apikey": 12345}) == ["apikey"]
    assert credential_literals({"type": "http", "headers": {"X-Key": 99}}) == [
        "headers.X-Key"
    ]

    looker = masked_config({"type": "looker", "use_client_oauth": "false"})
    assert looker["use_client_oauth"] == "false"
    assert (
        masked_config({"type": "looker", "useClientOAuth": True})["useClientOAuth"]
        is True
    )
    assert masked_config({"type": "elasticsearch", "apikey": 12345})["apikey"] == "***"
    http = masked_config(
        {"type": "http", "queryParams": {"key": 12345, "page": "2", "all": "true"}}
    )
    assert http["queryParams"] == {"key": "***", "page": "***", "all": "true"}
    # A Postgres driver option stays readable.
    pg = masked_config({"type": "postgres", "queryParams": {"pool_max_conns": "4"}})
    assert pg["queryParams"] == {"pool_max_conns": "4"}


def _host_refusal_body(
    doc: dict[str, Any], values: dict[str, str] | None = None
) -> str:
    """The full response body of the host check's refusal of ``doc``."""
    from pydantic import SecretStr

    from sources.service import _refuse_internal

    secrets = {k: SecretStr(v) for k, v in (values or {}).items()}
    with pytest.raises(ApiError) as caught:
        _refuse_internal("document", doc, secrets, "p1", "personal")
    assert caught.value.error_id == "source_host_refused"
    return bytes(caught.value.response().body).decode()


NO_HOST = "has no single host that can be checked"


def test_the_host_check_never_prints_a_substituted_secret() -> None:
    """A reference's value serves the check alone; the message shows a host
    reference as written and never the value of another one."""
    secret = "S3CRETX"
    mongo = {
        "type": "mongodb",
        "uri": "mongodb://app:${MONGO_PW}@db1.example.com:27017,"
        "db2.example.com:27017/shop",
    }
    body = _host_refusal_body(mongo, {"MONGO_PW": secret})
    assert NO_HOST in body and secret not in body

    mssql = {"type": "mssql", "connectionString": "Server=h;Password=${P}"}
    body = _host_refusal_body(mssql, {"P": secret})
    assert NO_HOST in body and secret not in body

    # A host written as a reference that resolves to loopback is still refused.
    body = _host_refusal_body(
        {"type": "postgres", "host": "${HOST}"}, {"HOST": "127.0.0.1"}
    )
    assert "'${HOST}'" in body and "loopback" in body

    # A password whose value moves the host the check reads shows the reason
    # but no host, and no part of the value.
    shifted = {"type": "postgres", "url": "postgres://u:${PW}@db.example.com/x"}
    body = _host_refusal_body(shifted, {"PW": "x@127.0.0.1/"})
    assert "the host it names resolves to a loopback or local address" in body
    assert "127.0.0.1" not in body


def test_the_access_warnings_fit_any_toolbox_type() -> None:
    from app.manifest.v3 import source_document

    _, warnings = source_document("document", {"type": "bigquery", "project": "p"})
    text = " ".join(warnings)
    assert "not enforced for type bigquery" in text
    assert "identity" in text
    assert not text.rstrip(".").endswith("use a read-only login")

    _, warnings = source_document(
        "document",
        {"type": "cockroachdb", "host": "h", "access": "read_write"},
    )
    text = " ".join(warnings)
    assert "write switch of their own" in text and "enableWriteMode" in text


def test_the_host_check_shows_only_a_strictly_parsed_host() -> None:
    """The refusal names the field and, at most, one host name, IP address or
    whole ``${NAME}`` that a strict parse of the field produced. A field that
    does not parse that way shows none of its value."""
    loopback = {"HOST": "127.0.0.1", "PW": "S3CRETX"}
    for doc, values, shown in (
        (
            {"type": "mongodb", "uri": "mongodb://app:hunter2@${HOST}/db"},
            loopback,
            "'${HOST}'",
        ),
        (
            {"type": "postgres", "url": "postgres://${HOST}/db=x?password=hunter2"},
            loopback,
            "'${HOST}'",
        ),
        (
            {"type": "postgres", "url": "postgres://u:hunter2@127.0.0.1:5432/db"},
            {},
            "'127.0.0.1'",
        ),
        ({"type": "redis", "address": "[::1]:6379"}, {}, "'[::1]'"),
    ):
        body = _host_refusal_body(doc, values)
        field = next(k for k in doc if k != "type")
        assert f"document.{field}: {shown}" in body
        assert "hunter2" not in body and "S3CRETX" not in body

    for doc, secret in (
        (
            {"type": "mssql", "connectionString": "Server=${HOST};Password=hunter2"},
            "hunter2",
        ),
        ({"type": "mssql", "connectionString": "Server=${HOST};Pwd=${PW}"}, "S3CRETX"),
        ({"type": "mssql", "connectionString": "Server=h;Password=hunter2"}, "hunter2"),
        ({"type": "mongodb", "uri": "mongodb://app:hunter2@h1:1,h2:2/db"}, "hunter2"),
        # A connection-string password that holds an @.
        (
            {
                "type": "mssql",
                "connectionString": "Server=h;Password=hun@ter2secretpart",
            },
            "ter2secretpart",
        ),
        # A URL password that holds a /, # or ?.
        (
            {"type": "postgres", "url": "postgres://u:pa/ss1secret@127.0.0.1/db"},
            "ss1secret",
        ),
        (
            {"type": "postgres", "url": "postgres://u:pa#ss2secret@127.0.0.1/db"},
            "ss2secret",
        ),
        (
            {"type": "postgres", "url": "postgres://u:pa?ss3secret@127.0.0.1/db"},
            "ss3secret",
        ),
        # A quoted or braced value that holds a ;.
        (
            {"type": "mssql", "connectionString": "Server=h;Password={se;cr@et4part}"},
            "et4part",
        ),
        (
            {"type": "mssql", "connectionString": 'Server=h;Password="se;cr@et5part"'},
            "et5part",
        ),
        # A space-separated DSN.
        (
            {"type": "postgres", "connectionString": "host=h password=sec@ret6part"},
            "ret6part",
        ),
        # A query after = in a path, beside a reference.
        (
            {
                "type": "postgres",
                "url": "postgres://u@h/db=x?password=sec@ret7part&${HOST}",
            },
            "ret7part",
        ),
        # A key=value string written after a scheme.
        (
            {
                "type": "mssql",
                "connectionString": "sqlserver://h;Password=hun@ter2secretpart",
            },
            "ter2secretpart",
        ),
        (
            {
                "type": "mssql",
                "connectionString": "sqlserver://h;Password=hun@ter2part:1433",
            },
            "ter2part",
        ),
        # A URL password that holds a = or ;.
        ({"type": "postgres", "url": "postgres://u:a=b;c@127.0.0.1/db"}, "a=b;c"),
    ):
        body = _host_refusal_body(doc, loopback)
        field = next(k for k in doc if k != "type")
        # A host the check read keeps its reason; either way no host shows.
        assert (
            f"document.{field}: {NO_HOST}" in body
            or f"document.{field}: the host it names " in body
        )
        assert secret not in body


def test_a_checked_host_that_cannot_be_shown_keeps_the_reason(monkeypatch) -> None:
    """A field whose host was checked but may not be shown gets the reason
    of the check without the host or the address it resolved to, and no part
    of a password or of a substituted value."""
    fake_source_dns(monkeypatch)
    for doc, values, reason, hidden in (
        (
            {"type": "postgres", "url": "postgres://u:abc=@127.0.0.1/db"},
            {},
            "resolves to a loopback or local address",
            ("abc", "127.0.0.1"),
        ),
        (
            {"type": "postgres", "url": "postgres://u:abc==@nonexistent.invalid/db"},
            {},
            "does not resolve",
            ("abc", "nonexistent"),
        ),
        (
            {"type": "postgres", "host": "db-${E}.internal"},
            {"E": "zq9val"},
            "does not resolve",
            ("zq9val",),
        ),
    ):
        body = _host_refusal_body(doc, values)
        field = next(k for k in doc if k != "type")
        assert f"document.{field}: the host it names {reason}; " in body
        assert NO_HOST not in body
        for part in hidden:
            assert part not in body
