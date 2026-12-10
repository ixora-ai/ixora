"""Agent-owned connections (an ixora/v3 agent's inline sources) in
:class:`connections.service.ConnectionsService`, and their bindings in
:class:`runtime.bindings.BindingsService`, over a fake engine, vault and
sign-on (no database, no IBM i)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from pydantic import SecretStr

from auth.principals import Principal
from connections.service import ConnectionManaged, ConnectionsService
from db.tables import agent_bindings, agent_sources, connections

ADAM = Principal(uuid4(), "adam", "member", False)
ROOT = Principal(uuid4(), "root", "admin", True)
PIN = "sha256:" + "ab" * 32


def _row(**fields: Any) -> SimpleNamespace:
    base = {
        "id": uuid4(),
        "owner_id": ADAM.id,
        "owner": "adam",
        "name": "sales.prod",
        "host": "ibmi.example.com",
        "port": 8076,
        "user_profile": "AGENTSVC",
        "options": {"access": "read call"},
        "tls_fingerprint": PIN,
        "password_secret_id": uuid4(),
        "credential_version": 3,
        "type": "ibmi",
        "scope": "personal",
        "access": "read_only",
        "config": {},
        "secret_ids": {},
        "agent_id": "sales",
        "agent_source": "prod",
        "system_name": "DEV",
        "release": "V7R5",
        "special_authorities": [],
        "group_profile": None,
        "created_at": None,
        "updated_at": None,
        "last_checked_at": None,
        "last_used_at": None,
        "is_default": False,
    }
    return SimpleNamespace(**{**base, **fields})


class _Vault:
    def __init__(self) -> None:
        self.puts: list[dict[str, Any]] = []
        self.deleted: list[Any] = []

    def put(self, **kwargs: Any) -> Any:
        self.puts.append(kwargs)
        return SimpleNamespace(id=kwargs.get("secret_id") or uuid4())

    def delete(self, secret_id: Any, **_: Any) -> None:
        self.deleted.append(secret_id)


@pytest.fixture
def env(monkeypatch) -> SimpleNamespace:
    engine = MagicMock()
    tx = engine.begin.return_value.__enter__.return_value
    tx.execute.return_value.scalar_one.return_value = 4
    vault = _Vault()
    service = ConnectionsService(engine=engine, vault=vault)  # type: ignore[arg-type]
    state: dict[str, Any] = {"row": None, "stored": "secret"}
    signed: list[str] = []
    retired: list[tuple[Any, int]] = []
    monkeypatch.setattr(service, "_row", lambda where: state["row"])
    monkeypatch.setattr(service, "_reveal", lambda row, **_: SecretStr(state["stored"]))
    monkeypatch.setattr(
        service,
        "_sign_on",
        lambda actor, server, options: (
            signed.append(server.host)
            or SimpleNamespace(
                system_name="DEV",
                release="V7R5",
                special_authorities=[],
                group_profile=None,
            )
        ),
    )
    monkeypatch.setattr(service, "retire", lambda cid, v: retired.append((cid, v)))
    monkeypatch.setattr(service, "by_id", lambda cid: SimpleNamespace(id=cid))
    return SimpleNamespace(
        service=service, tx=tx, engine=engine, vault=vault, state=state,
        signed=signed, retired=retired,
    )  # fmt: skip


def _put(env: SimpleNamespace, password: str = "secret", **fields: Any) -> Any:
    args = {
        "host": "ibmi.example.com",
        "port": 8076,
        "user": "agentsvc",
        "fingerprint": PIN,
        **fields,
    }
    return env.service.sign_on_agent_owned(
        ADAM, "sales", "prod", password=SecretStr(password), **args
    )


def _statements(tx: MagicMock) -> list[Any]:
    """The INSERT, UPDATE and DELETE statements ``tx`` ran."""
    return [
        call.args[0]
        for call in tx.execute.call_args_list
        if hasattr(call.args[0], "table")
    ]


def test_an_unchanged_source_does_not_sign_on(env) -> None:
    env.state["row"] = _row()
    _, status = _put(env)
    assert status == "unchanged"
    assert env.signed == [] and env.vault.puts == [] and env.tx.execute.call_count == 0


def test_a_new_password_signs_on_and_bumps_the_version(env) -> None:
    row = _row()
    env.state["row"] = row
    _, status = _put(env, password="rotated")
    assert status == "updated"
    assert env.signed == ["ibmi.example.com"]
    [put] = env.vault.puts
    assert put["secret_id"] == row.password_secret_id
    assert put["value"].get_secret_value() == "rotated"
    [update] = _statements(env.tx)
    params = update.compile().params
    assert params["host"] == "ibmi.example.com"
    assert env.retired == [(row.id, 3)]


def test_a_moved_source_is_changed_in_place(env) -> None:
    row = _row()
    env.state["row"] = row
    _, status = _put(env, host="other.example.com")
    assert status == "updated"
    assert env.vault.puts[0]["bound"]["host"] == "other.example.com"
    assert env.signed == ["other.example.com"]


def test_a_new_source_inserts_an_agent_owned_connection(env) -> None:
    _, status = _put(env, options={"access": "all"})
    assert status == "created"
    [insert] = _statements(env.tx)
    params = insert.compile().params
    assert params["is_default"] is False
    assert (params["agent_id"], params["agent_source"]) == ("sales", "prod")
    assert (params["type"], params["scope"], params["access"]) == (
        "ibmi",
        "personal",
        "read_write",
    )
    assert params["name"] == "sales.prod"
    assert params["owner_id"] == ADAM.id
    assert env.vault.puts[0]["owner_id"] == ADAM.id


def test_remove_agent_owned_drops_the_source_row_and_bindings_first(env) -> None:
    row = _row()
    env.engine.connect.return_value.__enter__.return_value.execute.return_value.all.return_value = [  # noqa: E501
        row
    ]
    assert env.service.remove_agent_owned("sales", actor=ADAM) == ["sales.prod"]
    tables = [stmt.table.name for stmt in _statements(env.tx)]
    assert tables == [agent_sources.name, agent_bindings.name, connections.name]
    assert env.vault.deleted == [row.password_secret_id]
    assert env.retired == [(row.id, 3)]


@pytest.mark.parametrize(
    "call",
    [
        lambda s: s.update(ADAM, "sales.prod", secrets={"PASSWORD": SecretStr("x")}),
        lambda s: s.remove(ADAM, "sales.prod"),
        lambda s: s.set_default(ADAM, "sales.prod"),
    ],
)
def test_the_connection_routes_refuse_a_managed_connection(
    env, monkeypatch, call
) -> None:
    monkeypatch.setattr(env.service, "_find", lambda owner, ref, scope=None: _row())
    with pytest.raises(ConnectionManaged) as caught:
        call(env.service)
    assert caught.value.agent_id == "sales"


def test_the_latest_applier_takes_the_connection_and_its_password(
    env, monkeypatch
) -> None:
    row = _row(owner_id=ADAM.id, owner="adam", config={"type": "x"})
    env.tx.execute.return_value.one_or_none.return_value = row
    monkeypatch.setattr(
        ConnectionsService, "_by_id_in", staticmethod(lambda tx, cid: cid)
    )
    env.service.put_agent_owned(
        ROOT,
        "sales",
        "prod",
        type_="ibmi",
        config={"host": "ibmi.example.com"},
        secret_ids={},
        access="read_only",
    )
    [put] = env.vault.puts
    assert (put["owner_id"], put["secret_id"]) == (ROOT.id, row.password_secret_id)
    assert put["bound"]["host"] == "ibmi.example.com"
    [update] = _statements(env.tx)
    assert update.compile().params["owner_id"] == ROOT.id


def test_bind_managed_upserts_the_slot(monkeypatch) -> None:
    from runtime.bindings import BindingsService

    engine = MagicMock()
    service = BindingsService(engine)
    connection_id = uuid4()
    service.bind_managed(ADAM, "sales", "prod", connection_id, "surface-1")
    tx = engine.begin.return_value.__enter__.return_value
    [statement] = [call.args[0] for call in tx.execute.call_args_list]
    from sqlalchemy.dialects import postgresql

    sql = str(statement.compile(dialect=postgresql.dialect()))
    assert "ON CONFLICT (agent_id, slot) DO UPDATE" in sql
    params = statement.compile(dialect=postgresql.dialect()).params
    assert params["connection_id"] == connection_id
    assert params["surface"] == "surface-1"
    assert params["allow_override"] is False


def test_forget_agent_forgets_the_sources_after_the_bindings(monkeypatch) -> None:
    import sources.service as sources_mod
    from runtime.bindings import BindingsService

    order: list[str] = []
    engine = MagicMock()
    engine.begin.return_value.__exit__.side_effect = lambda *_: order.append("bindings")
    monkeypatch.setattr(sources_mod, "forget_sources", lambda a: order.append(a))
    BindingsService(engine).forget_agent("sales")
    assert order == ["bindings", "sales"]


def test_forget_agent_keeps_the_sources_when_the_bindings_stay(monkeypatch) -> None:
    import sources.service as sources_mod
    from runtime.bindings import BindingsService

    forgotten: list[str] = []
    engine = MagicMock()
    engine.begin.side_effect = RuntimeError("database down")
    monkeypatch.setattr(sources_mod, "forget_sources", forgotten.append)
    with pytest.raises(RuntimeError):
        BindingsService(engine).forget_agent("sales")
    assert forgotten == []
