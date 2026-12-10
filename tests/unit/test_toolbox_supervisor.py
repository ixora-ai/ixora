"""toolbox.service and toolbox.supervisor against a real Toolbox binary.

These tests run the local ``toolbox`` (1.19) on a SQLite file in ``tmp_path``
and skip when the binary is absent. They start only their own children and
stop them (``stop_all``) at the end.
"""

from __future__ import annotations

import os
import sqlite3
import stat
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from toolbox import service
from toolbox.supervisor import Supervisor, child_env, mask, quote_value

needs_toolbox = pytest.mark.skipif(
    not service.available(), reason="the toolbox binary is not installed"
)

SOURCES = {"shop": {"type": "sqlite", "database": "${SHOP_DB}"}}
TOOLS = {
    "find": {
        "type": "sqlite-sql",
        "source": "shop",
        "description": "Customers in ${CITY}.",
        "statement": "SELECT id, name FROM customers WHERE city = ? ORDER BY id",
        "parameters": [{"name": "city", "type": "string", "description": "City"}],
        "confirm": True,
    }
}
PREBUILT = [{"source": "shop", "toolsets": ["all"]}]


@pytest.fixture
def shop_db(tmp_path: Path) -> str:
    path = tmp_path / "it's shop.db"  # a quote in the secret value
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE customers (id INTEGER, name TEXT, city TEXT)")
        db.executemany(
            "INSERT INTO customers VALUES (?, ?, ?)",
            [(1, "Ann", "Oslo"), (2, "Bo", "Rome"), (3, "Cy", "Oslo")],
        )
    return str(path)


@pytest.fixture
def supervisor(tmp_path: Path, shop_db: str) -> Iterator[Supervisor]:
    config = service.render(SOURCES, TOOLS, PREBUILT)
    sup = Supervisor(tmp_path / "data", loader=lambda _: (config, {"SHOP_DB": shop_db}))
    yield sup
    sup.stop_all()


def test_child_env_is_path_home_and_quoted_values(monkeypatch) -> None:
    monkeypatch.setenv("DB_PASS", "api-secret")
    env = child_env({"A": "it's"})
    assert set(env) == {"PATH", "HOME", "A"}
    assert env["A"] == "it''s"


def test_mask_hides_raw_and_quoted_values() -> None:
    text = "login it's failed (it''s)"
    assert mask(text, {"P": "it's"}) == "login *** failed (***)"
    assert quote_value("a'b'") == "a''b''"


@needs_toolbox
def test_validate_lists_the_tools(shop_db: str) -> None:
    tools = service.validate(SOURCES, TOOLS, PREBUILT, {"SHOP_DB": shop_db})
    assert tools[0] == {"name": "find", "description": "Customers in ${CITY}."}
    assert [t["name"] for t in tools[1:]] == ["execute_sql", "list_tables"]


@needs_toolbox
def test_validate_masks_secrets_in_the_rejection(tmp_path: Path) -> None:
    secret = str(tmp_path / "missing dir" / "db")
    with pytest.raises(service.ToolboxRejected) as caught:
        service.validate(SOURCES, TOOLS, [], {"SHOP_DB": secret})
    assert "unable to open database file" in caught.value.detail
    assert secret not in caught.value.detail

    with pytest.raises(service.ToolboxRejected, match="SHOP_DB"):
        service.validate(SOURCES, TOOLS, [], {})

    # Toolbox echoes a bad value; the detail carries none.
    mysql = {
        "m": {
            "type": "mysql",
            "host": "127.0.0.1",
            "port": 1,
            "queryTimeout": "${T}",
        }
    }
    with pytest.raises(service.ToolboxRejected) as caught:
        service.validate(mysql, {}, [], {"T": "it's-secret"})
    assert 'invalid queryTimeout "***"' in caught.value.detail
    assert "secret" not in caught.value.detail


@needs_toolbox
def test_ensure_call_and_stop(supervisor: Supervisor) -> None:
    assert supervisor.state("a1") == "stopped"
    port = supervisor.ensure("a1")
    assert supervisor.ensure("a1") == port
    assert supervisor.state("a1") == "running"

    path = supervisor.config_path("a1")
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert "it's shop" not in path.read_text()  # no secret in the file

    rows = service.call("a1", "find", {"city": "Oslo"}, supervisor=supervisor)
    assert rows == [{"id": 1, "name": "Ann"}, {"id": 3, "name": "Cy"}]
    assert service.call("a1", "find", {"city": "Nowhere"}, supervisor=supervisor) == []

    with pytest.raises(service.ToolError, match="readonly database"):
        service.call(
            "a1", "execute_sql", {"sql": "CREATE TABLE t (a)"}, supervisor=supervisor
        )
    with pytest.raises(service.ToolError, match='parameter "city" is required'):
        service.call("a1", "find", {}, supervisor=supervisor)

    supervisor.restart("a1")
    assert supervisor.state("a1") == "stopped"
    assert not path.exists()
    assert supervisor.ensure("a1") > 0
    supervisor.stop_all()
    assert supervisor.state("a1") == "stopped"


@needs_toolbox
def test_a_child_that_cannot_start_reports_why(tmp_path: Path) -> None:
    secret = str(tmp_path / "nowhere" / "db")
    config = service.render(SOURCES, TOOLS, [])
    sup = Supervisor(tmp_path / "data", loader=lambda _: (config, {"SHOP_DB": secret}))
    started = time.monotonic()
    with pytest.raises(service.ToolboxUnavailable) as caught:
        sup.ensure("bad")
    assert time.monotonic() - started < 10  # it fails on exit, not on timeout
    assert "unable to open database file" in caught.value.detail
    assert secret not in caught.value.detail
    assert sup.state("bad") == "error"
    assert sup.error("bad") == caught.value.detail
    sup.stop_all()


@needs_toolbox
def test_idle_children_are_stopped(supervisor: Supervisor) -> None:
    supervisor.idle_seconds = 0.0
    supervisor.ensure("a1")
    assert supervisor.reap_idle() == ["a1"]
    assert supervisor.state("a1") == "stopped"
    supervisor.ensure("a1")  # starts again on next use
    assert supervisor.state("a1") == "running"


def test_no_loader_or_no_sources_is_unavailable(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("IXORA_TOOLBOX_BIN", "/bin/sh")  # "installed"
    sup = Supervisor(tmp_path, loader=lambda _: None)
    with pytest.raises(service.ToolboxUnavailable, match="no Toolbox sources"):
        sup.ensure("a1")


def test_a_loader_that_fails_is_unavailable(tmp_path: Path, monkeypatch) -> None:
    # A restored agent has its version but no stored secrets until re-applied.
    monkeypatch.setenv("IXORA_TOOLBOX_BIN", "/bin/sh")

    def loader(_: str) -> None:
        raise LookupError("No stored value for SHOP_PASSWORD")

    sup = Supervisor(tmp_path, loader=loader)
    with pytest.raises(service.ToolboxUnavailable, match="SHOP_PASSWORD"):
        sup.ensure("a1")


def test_a_missing_binary_is_not_installed(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("IXORA_TOOLBOX_BIN", str(tmp_path / "no-toolbox"))
    assert not service.available()
    sup = Supervisor(tmp_path, loader=lambda _: ("", {}))
    with pytest.raises(service.ToolboxNotInstalled):
        sup.ensure("a1")
    with pytest.raises(service.ToolboxNotInstalled):
        service.validate(SOURCES, TOOLS, [], {})


@needs_toolbox
def test_a_read_only_sqlite_value_cannot_cut_its_uri(tmp_path: Path) -> None:
    secret = str(tmp_path / "a#b.db")
    with pytest.raises(service.ToolboxRejected, match="SHOP_DB holds"):
        service.validate(SOURCES, TOOLS, [], {"SHOP_DB": secret})
    assert not (tmp_path / "a").exists()


def test_stop_never_leaves_the_agent_directory(tmp_path: Path) -> None:
    sup = Supervisor(tmp_path / "data")
    for bad in ("..", "", "a/b"):
        with pytest.raises(ValueError, match="not an agent id"):
            sup.stop(bad)


def test_a_connect_error_keeps_its_last_attempt() -> None:
    from toolbox.supervisor import concise

    error = (
        "unable to connect: failed to connect to `user=shop_ro database=shop`:\n"
        "\t10.0.0.3:5432 (db): tls error: server refused TLS connection\n"
        '\t10.0.0.3:5432 (db): failed SASL auth: password authentication failed for user "shop_ro"'
    )
    assert concise(error) == (
        "unable to connect: failed to connect to `user=shop_ro database=shop`: "
        '10.0.0.3:5432 (db): failed SASL auth: password authentication failed for user "shop_ro"'
    )
    assert concise("one line") == "one line"
