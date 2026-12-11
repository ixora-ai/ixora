"""toolbox.service and toolbox.supervisor.

The tests marked ``needs_toolbox`` run the local ``toolbox`` (1.19) on a
SQLite file in ``tmp_path`` and skip when the binary is absent; the others
run a fake Toolbox (a Python HTTP server that answers ``/healthz``). Each
starts only its own children and stops them (``stop_all``) at the end.
"""

from __future__ import annotations

import os
import sqlite3
import stat
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from toolbox import service
from toolbox.supervisor import (
    ProcessKey,
    Rendered,
    Supervisor,
    binary,
    child_env,
    mask,
    quote_value,
)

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


AGENT = ProcessKey("agent", "a1", 1, (("shop", "c1", 1),))


@pytest.fixture
def supervisor(tmp_path: Path, shop_db: str) -> Iterator[Supervisor]:
    config = service.render(SOURCES, TOOLS, PREBUILT)
    sup = Supervisor(
        tmp_path / "data",
        idle_seconds=900,
        max_processes=24,
        loader=lambda *_: Rendered(config, {"SHOP_DB": shop_db}),
    )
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


def test_mask_hides_url_encoded_values() -> None:
    """A driver can echo a value from a DSN's query string URL-encoded."""
    text = 'invalid duration "sec+ret%2F%26%3D%25%3F" (sec%20ret%2F%26%3D%25%3F)'
    assert mask(text, {"Q": "sec ret/&=%?"}) == 'invalid duration "***" (***)'


def test_a_declared_name_cannot_replace_path_or_home(monkeypatch) -> None:
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    env = child_env({"PATH": "/nonexistent", "HOME": "/tmp/x", "A": "1"})
    assert env["PATH"] == "/usr/bin:/bin"
    assert env["HOME"] != "/tmp/x"


def test_the_binary_is_an_absolute_path(tmp_path: Path, monkeypatch) -> None:
    """The child's environment never decides which program runs."""
    fake = tmp_path / "toolbox"
    fake.write_text("#!/bin/sh\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    monkeypatch.delenv("IXORA_TOOLBOX_BIN", raising=False)
    assert binary() == str(fake)


_FAKE_TOOLBOX = """#!/usr/bin/env python3
import http.server, sys
port = int(sys.argv[sys.argv.index("--port") + 1])
class Healthy(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
    def log_message(self, *args):
        pass
http.server.HTTPServer(("127.0.0.1", port), Healthy).serve_forever()
"""


def _fake(tmp_path: Path, monkeypatch) -> Supervisor:
    fake = tmp_path / "fake-toolbox"
    fake.write_text(_FAKE_TOOLBOX)
    fake.chmod(0o755)
    monkeypatch.setenv("IXORA_TOOLBOX_BIN", str(fake))
    return Supervisor(
        tmp_path / "data",
        idle_seconds=900,
        max_processes=24,
        loader=lambda *_: Rendered("sources: {}\n", {}),
    )


@pytest.fixture
def fake(tmp_path: Path, monkeypatch) -> Iterator[Supervisor]:
    sup = _fake(tmp_path, monkeypatch)
    yield sup
    sup.stop_all()


def _key(kind: str = "agent", agent: str | None = "a1", conn: str = "c1") -> ProcessKey:
    return ProcessKey(kind, agent, 1 if agent else None, (("shop", conn, 1),))  # type: ignore[arg-type]


def _wait(predicate, seconds: float = 10) -> bool:  # type: ignore[no-untyped-def]
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def test_runs_of_one_key_share_a_process(fake: Supervisor) -> None:
    one, two = fake.lease(_key()), fake.lease(_key())
    assert one.process is two.process
    assert one.process.leases == 2
    path = fake.config_path(one.process)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert path.parent.parent.name == _key().digest()
    one.release()
    one.release()  # once only
    assert two.process.leases == 1
    two.release()
    # No lease and not draining: it stays until it is idle.
    assert fake.state(lambda k: True) == ("running", 1, None)
    other = fake.lease(_key(conn="c2"))  # another connection, another process
    assert other.process is not two.process
    other.release()


def test_drain_lets_held_runs_finish_then_stops(fake: Supervisor) -> None:
    held = fake.lease(_key())
    proc = held.process
    call = fake.begin_call(held)
    assert fake.drain(lambda k: k.agent_id == "a1") == 1
    assert fake.state(lambda k: True) == ("draining", 1, None)
    late = fake.lease(_key())  # loaded at that version: same process
    assert late.process is proc
    late.release()
    held.release()
    assert proc.alive()  # a call is still in flight
    fake.end_call(call)
    assert _wait(lambda: not proc.alive())
    assert _wait(lambda: not fake.directory(proc).exists())
    fresh = fake.lease(_key())
    assert fresh.process is not proc
    fresh.release()


def test_drain_of_an_idle_process_stops_it(fake: Supervisor) -> None:
    lease = fake.lease(_key())
    proc = lease.process
    lease.release()
    fake.drain(lambda k: True)
    assert _wait(lambda: not proc.alive())
    assert fake.state(lambda k: True) == ("stopped", 0, None)


def test_stop_is_immediate_and_a_call_moves_once(fake: Supervisor) -> None:
    held = fake.lease(_key())
    proc = held.process
    assert fake.stop(lambda k: "c1" in k.connection_ids()) == 1
    assert not proc.alive()
    assert not fake.directory(proc).exists()
    # The run's next call starts the key again and moves its lease there.
    moved = fake.begin_call(held)
    assert moved is not proc and moved.alive()
    assert held.process is moved and moved.leases == 1
    fake.end_call(moved)
    held.release()
    assert moved.leases == 0


def test_a_stopped_private_lease_does_not_move(fake: Supervisor) -> None:
    held = fake.lease(_key("tool", None), private=True)
    fake.stop(lambda k: True)
    with pytest.raises(service.ToolboxUnavailable):
        fake.begin_call(held)
    held.release()


def test_a_tool_process_is_its_own_and_stops_after_its_lease(fake: Supervisor) -> None:
    key = _key("tool", None)
    one = fake.lease(key, private=True)
    two = fake.lease(key, private=True)
    assert one.process is not two.process
    proc = one.process
    one.release()
    assert _wait(lambda: not proc.alive())
    two.release()


def test_the_ceiling_stops_the_idle_override_before_the_agent(
    tmp_path: Path, monkeypatch
) -> None:
    sup = _fake(tmp_path, monkeypatch)
    sup.max_processes = 2
    try:
        agent = sup.lease(_key("agent", "a1"))
        override = sup.lease(_key("override", "a1", "c9"))
        agent_proc, override_proc = agent.process, override.process
        agent.release()
        override.release()
        third = sup.lease(_key("explore", None, "c3"))
        assert _wait(lambda: not override_proc.alive())
        assert agent_proc.alive()
        busy = sup.lease(_key("agent", "a2", "c4"))  # stops the idle agent one
        assert _wait(lambda: not agent_proc.alive())
        with pytest.raises(service.ToolboxAtCapacity):
            sup.lease(_key("agent", "a3", "c5"))
        third.release()
        busy.release()
    finally:
        sup.stop_all()


def test_a_drain_while_starting_drains_once_running(
    tmp_path: Path, monkeypatch
) -> None:
    import threading

    sup = _fake(tmp_path, monkeypatch)
    started, go = threading.Event(), threading.Event()

    def loader(*_: object) -> Rendered:
        started.set()
        go.wait(5)
        return Rendered("sources: {}\n", {})

    sup._loader = loader
    leases: list[object] = []
    try:
        worker = threading.Thread(target=lambda: leases.append(sup.lease(_key())))
        worker.start()
        assert started.wait(5)
        waiter = threading.Thread(target=lambda: leases.append(sup.lease(_key())))
        waiter.start()  # waits for the start
        assert sup.drain(lambda k: True) == 1
        go.set()
        worker.join(10)
        waiter.join(10)
        assert len(leases) == 2
        proc = leases[0].process  # type: ignore[attr-defined]
        assert leases[1].process is proc  # type: ignore[attr-defined]
        assert proc.state == "draining"
        for lease in leases:
            lease.release()  # type: ignore[attr-defined]
        assert _wait(lambda: not proc.alive())
    finally:
        sup.stop_all()


def test_the_reaper_stops_idle_and_dead_processes(fake: Supervisor) -> None:
    held = fake.lease(_key())
    idle = fake.lease(_key(conn="c2"))
    idle_proc = idle.process
    idle.release()
    fake.idle_seconds = 0.0
    assert fake.reap() == [_key(conn="c2")]  # a lease keeps the other
    assert not idle_proc.alive()
    assert held.process.alive()
    held.process.process.kill()  # type: ignore[union-attr]
    held.process.process.wait()  # type: ignore[union-attr]
    assert fake.reap() == [_key()]
    held.release()


def test_a_broken_process_stops(fake: Supervisor) -> None:
    held = fake.lease(_key())
    proc = held.process
    fake.broken(proc)
    assert _wait(lambda: not proc.alive())
    held.release()


@needs_toolbox
def test_lease_call_and_reap(supervisor: Supervisor) -> None:
    assert supervisor.state(lambda k: True) == ("stopped", 0, None)
    lease = supervisor.lease(AGENT)
    path = supervisor.config_path(lease.process)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert "it's shop" not in path.read_text()  # no secret in the file

    rows = service.call_on(supervisor, lease, "find", {"city": "Oslo"})
    assert rows == [{"id": 1, "name": "Ann"}, {"id": 3, "name": "Cy"}]
    assert service.call(AGENT, "find", {"city": "Nowhere"}, supervisor=supervisor) == []
    with pytest.raises(service.ToolError, match="readonly database"):
        service.call(
            AGENT, "execute_sql", {"sql": "CREATE TABLE t (a)"}, supervisor=supervisor
        )
    with pytest.raises(service.ToolError, match='parameter "city" is required'):
        service.call(AGENT, "find", {}, supervisor=supervisor)
    assert lease.process.in_flight == 0
    assert lease.process.leases == 1
    lease.release()
    supervisor.idle_seconds = 0.0
    assert supervisor.reap() == [AGENT]
    assert not path.exists()


@needs_toolbox
def test_a_child_that_cannot_start_reports_why(tmp_path: Path) -> None:
    secret = str(tmp_path / "nowhere" / "db")
    config = service.render(SOURCES, TOOLS, [])
    sup = Supervisor(
        tmp_path / "data",
        idle_seconds=900,
        max_processes=24,
        loader=lambda *_: Rendered(config, {"SHOP_DB": secret}),
    )
    started = time.monotonic()
    with pytest.raises(service.ToolboxUnavailable) as caught:
        sup.lease(AGENT)
    assert time.monotonic() - started < 10  # it fails on exit, not on timeout
    assert "unable to open database file" in caught.value.detail
    assert secret not in caught.value.detail
    assert sup.state(lambda k: True) == ("error", 0, caught.value.detail)
    sup.stop_all()


def test_no_loader_is_unavailable(tmp_path: Path, monkeypatch) -> None:
    import toolbox.supervisor as supervisor_mod

    monkeypatch.setenv("IXORA_TOOLBOX_BIN", "/bin/sh")  # "installed"
    monkeypatch.setattr(supervisor_mod, "_loader", None)
    sup = Supervisor(tmp_path, idle_seconds=900, max_processes=24)
    with pytest.raises(service.ToolboxUnavailable, match="No Toolbox loader"):
        sup.lease(AGENT)


def test_a_loader_that_fails_is_unavailable(tmp_path: Path, monkeypatch) -> None:
    # A restored agent has its version but no stored secrets until re-applied.
    monkeypatch.setenv("IXORA_TOOLBOX_BIN", "/bin/sh")

    def loader(*_: object) -> Rendered:
        raise LookupError("No stored value for SHOP_PASSWORD")

    sup = Supervisor(tmp_path, idle_seconds=900, max_processes=24, loader=loader)
    with pytest.raises(service.ToolboxUnavailable, match="SHOP_PASSWORD"):
        sup.lease(AGENT)
    assert sup.processes(lambda k: True) == []


def test_a_missing_binary_is_not_installed(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("IXORA_TOOLBOX_BIN", str(tmp_path / "no-toolbox"))
    assert not service.available()
    sup = Supervisor(
        tmp_path, idle_seconds=900, max_processes=24, loader=lambda *_: Rendered("", {})
    )
    with pytest.raises(service.ToolboxNotInstalled):
        sup.lease(AGENT)
    with pytest.raises(service.ToolboxNotInstalled):
        service.validate(SOURCES, TOOLS, [], {})


def test_the_settings_default_the_idle_time_and_the_ceilings(tmp_path: Path) -> None:
    sup = Supervisor(tmp_path)
    assert (sup.idle_seconds, sup.max_processes, sup.max_calls) == (900, 12, 16)


def test_calls_in_flight_wait_for_a_slot_then_are_refused(fake: Supervisor) -> None:
    fake.max_calls = 2
    held = fake.lease(_key())
    first, second = fake.begin_call(held), fake.begin_call(held)
    with pytest.raises(service.ToolboxBusy, match="2 call slots"):
        fake.begin_call(held, wait=0)
    with pytest.raises(service.ToolboxAtCapacity):  # the same refusal kind
        fake.begin_call(held, wait=0.1)
    assert first.in_flight == 2

    # A waiting call takes the slot a finished call gives back.
    got: list[object] = []
    waiter = threading.Thread(target=lambda: got.append(fake.begin_call(held, wait=10)))
    waiter.start()
    time.sleep(0.1)
    assert not got
    fake.end_call(second)
    waiter.join(5)
    assert got == [first] and first.in_flight == 2

    # Another key's process has slots of its own.
    other = fake.lease(_key(conn="c2"))
    fake.end_call(fake.begin_call(other, wait=0))
    other.release()

    # A stop wakes a waiter, whose call moves to a fresh process.
    moved: list[object] = []
    waiter = threading.Thread(
        target=lambda: moved.append(fake.begin_call(held, wait=10))
    )
    waiter.start()
    time.sleep(0.1)
    fake.stop(lambda k: k == _key())
    waiter.join(10)
    assert moved and moved[0] is not first and moved[0].in_flight == 1
    fake.end_call(moved[0])
    held.release()


@needs_toolbox
def test_validate_lists_the_tools(shop_db: str) -> None:
    tools = service.validate(SOURCES, TOOLS, PREBUILT, {"SHOP_DB": shop_db})
    assert tools[0] == {"name": "find", "description": "Customers in ${CITY}."}
    assert [t["name"] for t in tools[1:]] == ["execute_sql", "list_tables"]


@needs_toolbox
def test_only_toolboxs_own_parse_error_is_a_parse_error() -> None:
    """A misspelt field is a ToolboxParseError. A database name that carries
    a line and the start of a parse error, echoed by a failed connect, is a
    plain rejection: the parse error is known by the scratch file it names."""
    base = {
        "type": "postgres",
        "host": "127.0.0.1",
        "port": "1",
        "user": "u",
        "password": "${PW}",
    }
    env = {"PW": "guess-1"}
    with pytest.raises(service.ToolboxParseError):
        service.validate({"p": {**base, "databse": "x"}}, {}, [], env)
    forged = {"p": {**base, "database": "x\nError: unable to parse"}}
    with pytest.raises(service.ToolboxRejected) as caught:
        service.validate(forged, {}, [], env)
    assert caught.value.detail.startswith("unable to parse")
    assert not isinstance(caught.value, service.ToolboxParseError)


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
def test_a_read_only_sqlite_value_cannot_cut_its_uri(tmp_path: Path) -> None:
    secret = str(tmp_path / "a#b.db")
    with pytest.raises(service.ToolboxRejected, match="SHOP_DB holds"):
        service.validate(SOURCES, TOOLS, [], {"SHOP_DB": secret})
    assert not (tmp_path / "a").exists()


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


def test_each_directory_of_a_config_is_its_owners_alone(fake: Supervisor) -> None:
    previous = os.umask(0o022)
    try:
        lease = fake.lease(_key())
    finally:
        os.umask(previous)
    path = fake.config_path(lease.process)
    for directory in (path.parent, path.parent.parent, path.parent.parent.parent):
        assert stat.S_IMODE(os.stat(directory).st_mode) == 0o700, directory
    lease.release()


def test_startup_removes_the_files_a_former_process_left(tmp_path: Path) -> None:
    stale = tmp_path / "data" / "toolbox" / "postgres-sales"
    stale.mkdir(parents=True)
    (stale / "tools.yaml").write_text("password: x\n")
    sup = Supervisor(tmp_path / "data", idle_seconds=9, max_processes=2, max_calls=2)
    sup.remove_files()
    assert not (tmp_path / "data" / "toolbox").exists()
    assert (tmp_path / "data").exists()


def test_call_on_waits_briefly_for_a_call_slot(tmp_path: Path, monkeypatch) -> None:
    """``call_on`` holds a worker thread while it waits: it gives up after
    a short wait, not the 60 s call timeout."""
    from toolbox.supervisor import ToolboxBusy

    sup = _fake(tmp_path, monkeypatch)
    sup.max_calls = 1
    try:
        lease = sup.lease(_key())
        busy = sup.begin_call(lease)
        started = time.monotonic()
        with pytest.raises(ToolboxBusy):
            service.call_on(sup, lease, "find", {})
        assert time.monotonic() - started < service.CALL_SLOT_SECONDS + 1
        sup.end_call(busy)
        lease.release()
    finally:
        sup.stop_all()


@needs_toolbox
def test_input_schema_lists_the_parameters_a_tool_declares(
    supervisor: Supervisor,
) -> None:
    """Explore sends ``output_format`` only where the tool declares it."""
    lease = supervisor.lease(AGENT)
    try:
        listed = service.input_schema(supervisor, lease, "list_tables")
        assert "output_format" in listed["properties"]
        assert set(service.input_schema(supervisor, lease, "find")["properties"]) == {
            "city"
        }
        assert service.input_schema(supervisor, lease, "nope") is None
    finally:
        lease.release()


@needs_toolbox
def test_validate_masks_a_literal_credential_toolbox_echoes() -> None:
    """Toolbox's parse error quotes the document's lines, a literal apikey
    with them."""
    source = {
        "type": "elasticsearch",
        "addresses": ["https://es.example.com:9200"],
        "apikey": "LITERALKEY123",
        "bogus": 1,
    }
    with pytest.raises(service.ToolboxRejected) as caught:
        service.validate({"es": source}, {}, [], {})
    assert "LITERALKEY123" not in caught.value.detail
    assert "apikey: ***" in caught.value.detail


def test_a_failed_start_masks_the_documents_literals(
    tmp_path: Path, monkeypatch
) -> None:
    """A child that exits with a literal header value in its error: the
    process's error (SourceView.error, SourceCheck.detail) has it masked,
    and the literal never enters the child's environment."""
    fake = tmp_path / "fake-toolbox"
    fake.write_text(
        "#!/usr/bin/env python3\nimport os, sys\n"
        "assert 'LITERALHDR99' not in ''.join(os.environ.values())\n"
        "sys.stderr.write('Error: bad header X-Api: LITERALHDR99 and ${A}\\n')\n"
        "sys.exit(1)\n"
    )
    fake.chmod(0o755)
    monkeypatch.setenv("IXORA_TOOLBOX_BIN", str(fake))
    doc = {"type": "http", "baseUrl": "https://x", "headers": {"X-Api": "LITERALHDR99"}}
    sup = Supervisor(
        tmp_path / "data",
        idle_seconds=900,
        max_processes=2,
        loader=lambda *_: Rendered(
            "sources: {}\n", {"A": "vaultvalue"}, {}, service.literals({"s": doc})
        ),
    )
    try:
        with pytest.raises(service.ToolboxUnavailable) as caught:
            sup.lease(_key())
        assert "LITERALHDR99" not in caught.value.detail
        assert "X-Api: ***" in caught.value.detail
    finally:
        sup.stop_all()


_SLOW_TOOLBOX = (
    "#!/usr/bin/env python3\nimport sys, time\n"
    "sys.stderr.write('connecting to db1.example.com as app with vaultvalue\\n')\n"
    "sys.stderr.flush()\ntime.sleep(30)\n"
)


def test_a_start_that_times_out_names_its_sources_and_what_toolbox_printed(
    tmp_path: Path, monkeypatch
) -> None:
    import toolbox.supervisor as supervisor_mod

    fake = tmp_path / "fake-toolbox"
    fake.write_text(_SLOW_TOOLBOX)
    fake.chmod(0o755)
    monkeypatch.setenv("IXORA_TOOLBOX_BIN", str(fake))
    monkeypatch.setattr(supervisor_mod, "READY_SECONDS", 1.0)
    sup = Supervisor(
        tmp_path / "data",
        idle_seconds=900,
        max_processes=2,
        loader=lambda *_: Rendered("sources: {}\n", {"A": "vaultvalue"}),
    )
    try:
        with pytest.raises(service.ToolboxUnavailable) as caught:
            sup.lease(_key())
    finally:
        sup.stop_all()
    detail = caught.value.detail
    assert "did not answer within 1 seconds" in detail
    assert "sources: shop" in detail
    assert "connecting to db1.example.com as app with ***" in detail
    assert "vaultvalue" not in detail


def test_a_load_that_times_out_names_its_sources_and_what_toolbox_printed(
    tmp_path: Path, monkeypatch
) -> None:
    fake = tmp_path / "fake-toolbox"
    fake.write_text(_SLOW_TOOLBOX)
    fake.chmod(0o755)
    monkeypatch.setenv("IXORA_TOOLBOX_BIN", str(fake))
    monkeypatch.setattr(service, "VALIDATE_SECONDS", 1)
    source = {
        "type": "mongodb",
        "uri": "mongodb://app:${PW}@db1.example.com:27017/shop",
    }
    with pytest.raises(service.ToolboxRejected) as caught:
        service.validate({"orders": source}, {}, [], {"PW": "vaultvalue"})
    detail = caught.value.detail
    assert "within 1 seconds" in detail
    assert "sources: orders" in detail
    assert "connecting to db1.example.com as app with ***" in detail
    assert "vaultvalue" not in detail


@needs_toolbox
@pytest.mark.parametrize("password", ["plainpw77", "S3cr'et\"x\\y"])
def test_validate_masks_a_literal_url_password_in_any_quoting(password: str) -> None:
    """Toolbox quotes the document it echoes: a password with a quote or a
    backslash comes back escaped, and is masked in that form too."""
    source = {
        "type": "mongodb",
        "uri": f"mongodb://app:{password}@db1.example.com:27017/shop",
        "bogus": 1,
    }
    with pytest.raises(service.ToolboxRejected) as caught:
        service.validate({"orders": source}, {}, [], {})
    detail = caught.value.detail
    assert "app:***@db1" in detail
    for leaked in ("plainpw77", "S3cr", 'et\\"x'):
        assert leaked not in detail


def test_only_the_runs_own_tool_name_reads_as_a_load_that_worked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A load that worked ends with Toolbox's "tool not found" for the tool
    validate names, afresh for each run. The same words for any other name,
    which a source could echo, are a rejection."""
    fake = tmp_path / "toolbox"
    fake.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "name = sys.argv[sys.argv.index('invoke') + 1]\n"
        "said = open(sys.argv[sys.argv.index('--config') + 1]).read()\n"
        "if 'forge' in said:\n"
        "    name = '__ixora_validate__'\n"
        "sys.stderr.write('Error: tool \"' + name + '\" not found\\n')\n"
        "sys.exit(1)\n"
    )
    fake.chmod(0o755)
    monkeypatch.setenv("IXORA_TOOLBOX_BIN", str(fake))
    good = {"s": {"type": "sqlite", "database": "/data/a.db"}}
    assert service.validate(good, {}, [], {}) == []
    forged = {"s": {"type": "sqlite", "database": "/data/forge.db"}}
    with pytest.raises(service.ToolboxRejected):
        service.validate(forged, {}, [], {})


def _fake_parse_error(tmp_path: Path, path_expr: str) -> Path:
    """A Toolbox binary that prints a parse error naming ``path_expr`` (Python
    evaluated in the fake, with ``config`` the path passed with --config)."""
    fake = tmp_path / "toolbox"
    fake.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "config = sys.argv[sys.argv.index('--config') + 1]\n"
        f"named = {path_expr}\n"
        "sys.stderr.write('Error: unable to parse config file at \"' + named"
        ' + \'": yaml: unknown field "databse"\\n\')\n'
        "sys.exit(1)\n"
    )
    fake.chmod(0o755)
    return fake


def test_a_parse_error_naming_the_runs_scratch_file_is_a_parse_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Toolbox's parse error for the file validate passed with --config is a
    :class:`ToolboxParseError`, and its text names the source document."""
    monkeypatch.setenv("IXORA_TOOLBOX_BIN", str(_fake_parse_error(tmp_path, "config")))
    good = {"s": {"type": "sqlite", "database": "/data/a.db"}}
    with pytest.raises(service.ToolboxParseError) as info:
        service.validate(good, {}, [], {})
    assert "the source document" in str(info.value)
    assert "ixora-toolbox-" not in str(info.value)


def test_a_parse_error_naming_another_path_is_a_plain_rejection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same words for any other path, which a source could echo, are a
    plain :class:`ToolboxRejected`, not a parse error."""
    monkeypatch.setenv(
        "IXORA_TOOLBOX_BIN",
        str(_fake_parse_error(tmp_path, "'/data/acmedev/tools.yaml'")),
    )
    good = {"s": {"type": "sqlite", "database": "/data/a.db"}}
    with pytest.raises(service.ToolboxRejected) as info:
        service.validate(good, {}, [], {})
    assert type(info.value) is service.ToolboxRejected
