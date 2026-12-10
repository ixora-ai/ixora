"""``POST /connections/{ref}/explore``: every op through the route, its refusals,
and its log line.

The connections service is a fake whose ``explore_target`` returns a canned
target; ``get_pool`` is a recorder that captures the SQL, binds, and row cap each
op produced and replays canned rows. The toolkit, ``ExploreBackend``, and the
read-only gates are the real ones.
"""

from __future__ import annotations

import asyncio
import logging
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import httpx
import pytest
import uvicorn
import yaml
from agno.os.middleware.trailing_slash import TrailingSlashMiddleware
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from starlette.types import ASGIApp, Receive, Scope, Send

import agents.tools.ibmi.backends.mapepire as mp_mod
import connections.explore as explore_mod
import connections.router as router_mod
from auth.principals import Principal
from config import settings
from connections.service import (
    ConnectionNotFound,
    ConnectionNotOwned,
    ConnectionTarget,
)
from mapepire import DaemonServer, MapepirePool, QueryResult
from vault import VaultError, VaultUnavailable

ADAM = Principal(id=UUID(int=1), name="adam", role="member", is_admin=False)
CONN_ID = UUID(int=7)
TARGET = ConnectionTarget(
    connection_id=CONN_ID,
    name="adam@acmedev",
    user="ADAM",
    system_name="ACMEDEV",
    server=DaemonServer(
        host="acmedev.example.com",
        user="ADAM",
        password=SecretStr("pw"),
        fingerprint="sha256:" + "0" * 64,
    ),
    jdbc_options={"access": "read call"},
    access="read call",
    pool_key=f"conn:{CONN_ID}:v1:explore",
    owner="adam",
)
REF = "adam@acmedev"
URL = f"/connections/{REF}/explore"


@dataclass
class FakeService:
    target: ConnectionTarget = TARGET
    error: Exception | None = None
    calls: list[tuple[Principal, str]] = field(default_factory=list)

    def explore_connection(self, owner: Principal, ref: str) -> Any:
        self.calls.append((owner, ref))
        if self.error is not None:
            raise self.error
        return SimpleNamespace(type="ibmi", id=self.target.connection_id)

    def explore_target(self, owner: Principal, ref: str) -> ConnectionTarget:
        return self.target


@dataclass
class FakePool:
    rows: list[dict[str, Any]] = field(default_factory=lambda: [{"A": 1}])
    is_done: bool = True
    calls: list[tuple[str, list[Any] | None, int]] = field(default_factory=list)
    pool_kwargs: dict[str, Any] = field(default_factory=dict)

    async def execute(
        self, sql: str, parameters: list[Any] | None = None, **kwargs: Any
    ) -> QueryResult:
        self.calls.append((sql, parameters, kwargs["max_rows"]))
        return QueryResult.model_validate(
            {
                "id": "1",
                "success": True,
                "execution_time": 3,
                "has_results": True,
                "data": self.rows,
                "is_done": self.is_done,
                "metadata": {"column_count": 1, "job": "1/QUSER/QZDASOINIT"},
            }
        )


class _As:
    """Sets ``request.state.principal`` like the auth middleware."""

    def __init__(self, app: ASGIApp, principal: Principal) -> None:
        self.app = app
        self.principal = principal

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        scope.setdefault("state", {})["principal"] = self.principal
        await self.app(scope, receive, send)


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch) -> FakeService:
    fake = FakeService()
    monkeypatch.setattr(explore_mod, "get_connections_service", lambda: fake)
    return fake


@pytest.fixture
def pool(monkeypatch: pytest.MonkeyPatch) -> FakePool:
    fake = FakePool()

    def _get_pool(server: Any, **kwargs: Any) -> FakePool:
        fake.pool_kwargs = kwargs
        return fake

    monkeypatch.setattr(mp_mod, "get_pool", _get_pool)
    return fake


@pytest.fixture
def client(service: FakeService, pool: FakePool) -> TestClient:
    app = FastAPI()
    app.include_router(router_mod.connections_router)
    app.add_middleware(_As, principal=ADAM)
    return TestClient(app)


Post = Callable[..., dict[str, Any]]


@pytest.fixture
def post(client: TestClient) -> Post:
    """POST one op; the envelope of a 200."""

    def _post(**body: Any) -> dict[str, Any]:
        response = client.post(URL, json=body)
        assert response.status_code == 200, response.text
        result: dict[str, Any] = response.json()
        return result

    return _post


def _stamped(env: dict[str, Any]) -> None:
    assert env["meta"]["via"] == "explore"
    assert env["meta"]["ran_as"] == "ADAM@ACMEDEV"
    assert env["meta"]["connection"] == "adam@acmedev"


# ---------------------------------------------------------------------------
# Each op
# ---------------------------------------------------------------------------


# ``cap`` is the op's row cap; the pool is asked for one row more, so that a
# result of exactly ``cap`` rows reads as complete.
@pytest.mark.parametrize(
    ("body", "command", "sql_part", "binds", "cap"),
    [
        (
            {"op": "schemas", "filter": "QI%"},
            "list_schemas",
            "FROM QSYS2.SYSSCHEMAS WHERE SCHEMA_NAME LIKE UPPER(?) ORDER BY",
            ["QI%", 0, 101],
            100,
        ),
        (
            {"op": "tables", "schema_name": "QIWS"},
            "list_tables",
            "FROM QSYS2.SYSTABLES T",
            ["QIWS", "*ALL", "*ALL", 0, 101],
            100,
        ),
        (
            {"op": "columns", "schema_name": "QIWS", "table_name": "QCUSTCDT"},
            "list_columns",
            "FROM QSYS2.SYSCOLUMNS2",
            ["QIWS", "QCUSTCDT"],
            1000,
        ),
        (
            {
                "op": "related",
                "schema_name": "QIWS",
                "table_name": "QCUSTCDT",
                "object_type": "index",
            },
            "list_related",
            "SYSTOOLS.RELATED_OBJECTS",
            ["QIWS", "QCUSTCDT", "INDEX"],
            1000,
        ),
        (
            {"op": "validate", "statement": "SELECT * FROM QIWS.QCUSTCDT"},
            "validate_sql",
            "NAMING => '*SQL'",
            ["SELECT * FROM QIWS.QCUSTCDT"],
            1000,
        ),
        (
            {"op": "sql", "statement": "SELECT * FROM QIWS.QCUSTCDT"},
            "run_sql",
            "SELECT * FROM QIWS.QCUSTCDT",
            None,
            100,
        ),
        (
            {"op": "services", "filter": "ACTIVE_JOB%"},
            "discover_services",
            "FROM QSYS2.SERVICES_INFO WHERE SERVICE_NAME LIKE 'ACTIVE_JOB%'",
            None,
            1000,
        ),
    ],
)
def test_each_op_runs_its_query_as_the_connection(
    post: Post,
    pool: FakePool,
    service: FakeService,
    body: dict[str, Any],
    command: str,
    sql_part: str,
    binds: list[Any] | None,
    cap: int,
) -> None:
    env = post(**body)

    assert env["ok"] is True
    assert env["command"] == command
    _stamped(env)
    [(sql, sent, rows)] = pool.calls
    assert sql_part in sql
    assert (sent, rows) == (binds, cap + 1)
    assert service.calls == [(ADAM, REF)]
    assert pool.pool_kwargs == {
        "jdbc_options": {"access": "read call"},
        "key": f"conn:{CONN_ID}:v1:explore",
        "lookup_as": "adam",
        "max_size": 2,
        "min_idle": 0,
        "acquire_timeout": 10.0,
    }


def test_describe_returns_the_ddl(post: Post, pool: FakePool) -> None:
    pool.rows = [{"SRCDTA": "CREATE VIEW QSYS2.SYSTABLES ("}, {"SRCDTA": "  X INT)"}]

    env = post(op="describe", object_name="QSYS2.SYSTABLES", object_type="VIEW")

    [(sql, binds, _)] = pool.calls
    assert sql.startswith("CALL QSYS2.GENERATE_SQL(")
    assert binds == ["SYSTABLES", "QSYS2", "VIEW"]
    assert env["data"]["sql"] == "CREATE VIEW QSYS2.SYSTABLES (\n  X INT)"
    _stamped(env)


@pytest.mark.parametrize(("fetched", "truncated"), [(101, True), (100, False)])
def test_a_listing_reports_truncation_only_when_more_exist(
    post: Post, pool: FakePool, fetched: int, truncated: bool
) -> None:
    pool.rows = [{"SCHEMA_NAME": f"S{i}"} for i in range(fetched)]
    pool.is_done = False  # what Mapepire answers for any exactly full page

    env = post(op="schemas")

    assert env["meta"]["rows"] == 100
    assert env["meta"].get("truncated", False) is truncated


def test_validate_parses_with_the_connections_naming(
    post: Post, pool: FakePool, service: FakeService
) -> None:
    service.target = replace(
        TARGET, jdbc_options={"access": "read call", "naming": "system"}
    )

    post(op="validate", statement="SELECT * FROM QIWS/QCUSTCDT")

    [(sql, binds, _)] = pool.calls
    assert "NAMING => '*SYS'" in sql
    assert binds == ["SELECT * FROM QIWS/QCUSTCDT"]


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT '--', C FROM FINAL TABLE (INSERT INTO MYLIB.T (C) VALUES 1)",
        'SELECT "--" FROM FINAL TABLE (INSERT INTO MYLIB.T (C) VALUES 1)',
        "VALUES NEXT VALUE FOR MYLIB.SEQ",
        "VALUES MQSEND('x')",
        "VALUES QSYS2.QCMDEXC('DLTLIB X')",
        "CALL QSYS2.QCMDEXC('DSPLIBL')",
        "DELETE FROM QIWS.QCUSTCDT",
        # Db2 for i nests bracketed comments: the ``'`` is comment text.
        "/* /* */ SELECT ' */ CALL QSYS2.QCMDEXC('DLTLIB X') --'",
        "SELECT * FROM /* /* */ ' */ FINAL TABLE (INSERT INTO MYLIB.T (C) VALUES 1) --'",
        "VALUES SYSTOOLS.SEND_EMAIL(TO_EMAIL => 'x@y', SUBJECT => 's', BODY => 'b')",
    ],
)
def test_a_statement_the_gate_refuses_is_an_envelope(
    post: Post, pool: FakePool, statement: str
) -> None:
    env = post(op="sql", statement=statement)

    assert env["ok"] is False
    assert env["error"]["code"] == "PREFLIGHT_READ_ONLY_VIOLATION"
    _stamped(env)
    assert pool.calls == []


# ---------------------------------------------------------------------------
# Refusals
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "status", "error_id"),
    [
        (ConnectionNotFound("Connection 'x' not found"), 404, "connection_not_found"),
        (ConnectionNotOwned("belongs to bob"), 403, "connection_not_owned"),
        (VaultError("failed to decrypt"), 409, "credential_unreadable"),
        (VaultUnavailable("no key file"), 503, "vault_unavailable"),
    ],
)
def test_connection_refusals_carry_their_status_and_error_id(
    client: TestClient,
    service: FakeService,
    pool: FakePool,
    error: Exception,
    status: int,
    error_id: str,
) -> None:
    service.error = error

    response = client.post(URL, json={"op": "schemas"})

    assert response.status_code == status
    assert response.json() == {"detail": str(error), "error_id": error_id}
    assert pool.calls == []


@pytest.mark.parametrize(
    "body",
    [
        {"op": "drop"},
        {"op": "schemas", "include_system": False},
        {"op": "sql", "statement": "S" * 10_001},
        {"op": "sql", "statement": "SELECT 1 FROM SYSIBM.SYSDUMMY1", "limit": 0},
        {"op": "tool", "tool": "t", "tools": {"ibmi": "not a mapping"}},
    ],
    ids=["unknown-op", "extra-key", "long-statement", "limit-0", "bad-tools"],
)
def test_a_body_that_does_not_validate_is_invalid_request(
    client: TestClient, service: FakeService, body: dict[str, Any]
) -> None:
    response = client.post(URL, json=body)

    assert response.status_code == 422
    assert response.json()["error_id"] == "invalid_request"
    assert service.calls == []


@pytest.mark.parametrize("name", ["SYSTABLES", "A.B.C"], ids=["bare", "two-dots"])
def test_a_describe_that_is_not_schema_object_is_refused_before_the_reveal(
    post: Post, service: FakeService, name: str
) -> None:
    env = post(op="describe", object_name=name)

    assert env["error"]["code"] == "PREFLIGHT_INVALID_INPUT"
    assert "SCHEMA.OBJECT" in env["error"]["message"]
    assert "meta" not in env
    assert service.calls == []


# ---------------------------------------------------------------------------
# tool: a manifest's SQL tool, resolved as apply resolves it
# ---------------------------------------------------------------------------


def _tool_body(
    name: str,
    ibmi: dict[str, Any] | None = None,
    *,
    ibmi_files: tuple[str, ...] = (),
    files: dict[str, str] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """The body ``ixora explore tool`` sends: the manifest's ``tools`` block and
    the ``ibmi_files`` texts."""
    tools = {"ibmi": ibmi or {}, "ibmi_files": list(ibmi_files)}
    return {"op": "tool", "tool": name, "tools": tools, "files": files or {}, **extra}


HOLDS = {
    "description": "Orders on hold for one customer",
    "parameters": [
        {"name": "customer", "type": "string", "required": True},
        {"name": "limit", "type": "integer", "default": 10},
    ],
    "statement": "SELECT * FROM ORDLIB.ORDHDR WHERE CUST = :customer FETCH FIRST :limit ROWS ONLY",
}


def test_a_tool_runs_with_its_parameters_bound(
    client: TestClient, pool: FakePool
) -> None:
    response = client.post(
        URL,
        json=_tool_body(
            "holds", {"holds": HOLDS}, parameters={"customer": "ACME", "limit": "5"}
        ),
    )

    env = response.json()
    assert env["ok"] is True, env
    assert env["command"] == "run_tool"
    _stamped(env)
    assert pool.calls == [
        (
            "SELECT * FROM ORDLIB.ORDHDR WHERE CUST = ? FETCH FIRST ? ROWS ONLY",
            ["ACME", 5],
            100 + 1,  # the default cap of 100, and the row that reports truncation
        )
    ]


def test_a_tool_from_an_ibmi_file_runs(client: TestClient, pool: FakePool) -> None:
    text = yaml.safe_dump({"tools": {"holds": HOLDS}})

    response = client.post(
        URL,
        json=_tool_body(
            "holds",
            ibmi_files=("tools/holds.yaml",),
            files={"tools/holds.yaml": text},
            parameters={"customer": "A"},
        ),
    )

    assert response.json()["ok"] is True
    assert pool.calls[0][1] == ["A", 10]


def test_limit_is_capped_at_ibmi_max_rows(
    client: TestClient, pool: FakePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings.tools, "ibmi_max_rows", 1000)

    client.post(
        URL,
        json=_tool_body(
            "holds", {"holds": HOLDS}, parameters={"customer": "A"}, limit=5000
        ),
    )

    assert pool.calls[0][2] == 1000 + 1


@pytest.mark.parametrize(
    ("files", "detail"),
    [
        ({"tools/t.yaml": "tools: [unclosed\n"}, "invalid YAML"),
        ({}, "not in the bundle"),
    ],
    ids=["bad-yaml", "missing-file"],
)
def test_a_manifest_that_does_not_resolve_is_manifest_invalid(
    client: TestClient, service: FakeService, files: dict[str, str], detail: str
) -> None:
    body = _tool_body("holds", ibmi_files=("tools/t.yaml",), files=files)

    response = client.post(URL, json=body)

    assert response.status_code == 400
    assert response.json()["error_id"] == "manifest_invalid"
    assert detail in response.json()["detail"]
    assert service.calls == []


@pytest.mark.parametrize(
    "name", ["nope", "list_commands"], ids=["unknown", "repo-tool"]
)
def test_a_tool_the_manifest_does_not_define_is_unknown_tool(
    client: TestClient, service: FakeService, name: str
) -> None:
    response = client.post(URL, json=_tool_body(name, {"holds": HOLDS, "b": HOLDS}))

    assert response.status_code == 422
    assert response.json() == {
        "detail": f"Tool '{name}' is not in this manifest; it defines: holds, b",
        "error_id": "unknown_tool",
    }
    assert service.calls == []


def test_a_manifest_without_tools_says_so(
    client: TestClient, service: FakeService
) -> None:
    response = client.post(URL, json=_tool_body("holds"))

    assert response.status_code == 422
    assert response.json()["detail"] == (
        "Tool 'holds' is not in this manifest; it defines no tools"
    )


def test_an_inline_tool_the_schema_refuses_is_manifest_invalid(
    client: TestClient, service: FakeService
) -> None:
    bad = {**HOLDS, "parameters": [{"name": "customer", "type": "weird"}]}

    response = client.post(URL, json=_tool_body("holds", {"holds": bad}))

    assert response.status_code == 400
    assert response.json()["error_id"] == "manifest_invalid"
    assert "tools.holds.parameters.0.type" in response.json()["detail"]
    assert service.calls == []


def test_a_tool_without_a_statement_is_manifest_invalid(
    client: TestClient, service: FakeService
) -> None:
    response = client.post(URL, json=_tool_body("x", {"x": {"description": "d"}}))

    assert response.status_code == 400
    assert response.json() == {
        "detail": "tools: 'x' has no statement.",
        "error_id": "manifest_invalid",
    }
    assert service.calls == []


def test_a_write_tool_is_refused_before_the_reveal(
    post: Post, service: FakeService, pool: FakePool
) -> None:
    write = {**HOLDS, "confirm": True}

    env = post(**_tool_body("holds", {"holds": write}, parameters={"customer": "A"}))

    assert env["error"]["code"] == "PREFLIGHT_READ_ONLY_VIOLATION"
    assert "--bypass-confirmations" in env["error"]["message"]
    assert "meta" not in env
    assert service.calls == [] and pool.calls == []


@pytest.mark.parametrize("name", ["holds", "list_commands"], ids=["own", "repo-name"])
def test_a_disabled_tool_is_refused_without_falling_back_to_the_repo(
    post: Post, service: FakeService, pool: FakePool, name: str
) -> None:
    env = post(**_tool_body(name, {name: {**HOLDS, "enabled": False}}))

    assert env["error"]["code"] == "PREFLIGHT_INVALID_INPUT"
    assert "disabled" in env["error"]["message"]
    assert service.calls == [] and pool.calls == []


@pytest.mark.parametrize("pattern", ["^(a+)+$", "^(a|a)+$"])
def test_a_backtracking_pattern_answers_within_its_time_limit(
    post: Post, pool: FakePool, pattern: str
) -> None:
    spec = {
        "description": "d",
        "parameters": [{"name": "v", "type": "string", "pattern": pattern}],
        "statement": "SELECT * FROM T WHERE V = :v",
    }
    start = time.monotonic()

    env = post(**_tool_body("t", {"t": spec}, parameters={"v": "a" * 40 + "!"}))

    assert time.monotonic() - start < 2
    assert env["error"]["code"] == "PREFLIGHT_INVALID_INPUT"
    assert pool.calls == []


def test_many_parameters_share_one_pattern_time_limit(
    post: Post, pool: FakePool
) -> None:
    """Each match stays under the limit on its own; together they do not."""
    names = [f"p{i}" for i in range(200)]
    spec = {
        "description": "d",
        "parameters": [
            {"name": n, "type": "string", "pattern": "^(?:(?:a|a)+!X|[a!]+)$"}
            for n in names
        ],
        "statement": "SELECT 1 FROM SYSIBM.SYSDUMMY1",
    }
    start = time.monotonic()

    env = post(
        **_tool_body("t", {"t": spec}, parameters=dict.fromkeys(names, "a" * 20 + "!"))
    )

    assert time.monotonic() - start < 2
    assert env["error"]["code"] == "PREFLIGHT_INVALID_INPUT"
    assert pool.calls == []


def test_a_read_only_tool_that_calls_is_refused(post: Post, pool: FakePool) -> None:
    spec = {"description": "d", "statement": "CALL ORDLIB.RELEASE_HOLD(1)"}

    env = post(**_tool_body("t", {"t": spec}))

    assert env["error"]["code"] == "PREFLIGHT_READ_ONLY_VIOLATION"
    assert pool.calls == []


# ---------------------------------------------------------------------------
# The log line
# ---------------------------------------------------------------------------


def _explore_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.getMessage() == "ibmi.explore"]


@pytest.mark.parametrize(
    ("body", "error", "outcome", "ok", "connected"),
    [
        (
            {"op": "sql", "statement": "SELECT 'SENTINEL_STMT' FROM SYSIBM.SYSDUMMY1"},
            None,
            None,
            True,
            True,
        ),
        (
            {"op": "sql", "statement": "VALUES QCMDEXC('SENTINEL_STMT')"},
            None,
            "PREFLIGHT_READ_ONLY_VIOLATION",
            False,
            True,
        ),
        (
            {"op": "schemas"},
            ConnectionNotOwned("no"),
            "ConnectionNotOwned",
            False,
            False,
        ),
        (
            {"op": "schemas"},
            ConnectionNotFound("no"),
            "ConnectionNotFound",
            False,
            False,
        ),
        (
            _tool_body("nope", {"holds": HOLDS}, parameters={"c": "SENTINEL_PARAM"}),
            None,
            "unknown_tool",
            False,
            False,
        ),
        (
            _tool_body("x", {"x": {"description": "d"}}),
            None,
            "manifest_invalid",
            False,
            False,
        ),
        (
            {"op": "describe", "object_name": "SENTINEL_STMT"},
            None,
            "PREFLIGHT_INVALID_INPUT",
            False,
            False,
        ),
        (
            _tool_body(
                "holds", {"holds": HOLDS}, parameters={"customer": "SENTINEL_PARAM"}
            ),
            None,
            None,
            True,
            True,
        ),
    ],
    ids=[
        "success",
        "envelope-refusal",
        "not-owned",
        "not-found",
        "unknown-tool",
        "manifest-invalid",
        "unqualified-describe",
        "tool",
    ],
)
def test_every_request_logs_one_line_without_statement_or_values(
    client: TestClient,
    service: FakeService,
    caplog: pytest.LogCaptureFixture,
    body: dict[str, Any],
    error: Exception | None,
    outcome: str | None,
    ok: bool,
    connected: bool,
) -> None:
    service.error = error
    caplog.set_level(logging.INFO)

    client.post(URL, json=body)

    [record] = _explore_records(caplog)
    fields = vars(record)
    assert record.name == "connections.explore"
    assert (fields["principal"], fields["ref"], fields["op"]) == (
        "adam",
        REF,
        body["op"],
    )
    assert (fields["outcome"], fields["ok"]) == (outcome, ok)
    assert fields["connection_id"] == (str(CONN_ID) if connected else None)
    for sentinel in ("SENTINEL_STMT", "SENTINEL_PARAM"):
        assert sentinel not in caplog.text
        for logged in caplog.records:
            assert all(sentinel not in str(v) for v in vars(logged).values())


# ---------------------------------------------------------------------------
# A stored connection whose host cannot be reached
# ---------------------------------------------------------------------------


def _free_port() -> int:
    """A port nothing listens on: connecting is refused."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_an_unreachable_host_says_no_more_than_that(
    service: FakeService,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A member who controls a DNS name can store a connection to it, then
    point the name at internal addresses: why each one failed (refused, no
    such host, ...) would map the API's network. The server log has it."""
    monkeypatch.setattr(
        mp_mod,
        "get_pool",
        lambda server, *, key, **kwargs: MapepirePool(server, **kwargs),
    )
    app = FastAPI()
    app.include_router(router_mod.connections_router)
    app.add_middleware(_As, principal=ADAM)
    caplog.set_level(logging.INFO, logger=mp_mod.__name__)
    messages = []
    with TestClient(app) as client:
        for host, port in (("127.0.0.1", _free_port()), ("no-such-host.invalid", 8076)):
            server = TARGET.server.model_copy(update={"host": host, "port": port})
            service.target = replace(TARGET, server=server)
            env = client.post(
                URL, json={"op": "sql", "statement": "SELECT 1 FROM SYSIBM.SYSDUMMY1"}
            ).json()
            assert env["error"]["code"] == "RUNTIME_MAPEPIRE_UNREACHABLE"
            messages.append(env["error"]["message"])

    assert len(set(messages)) == 1, messages
    assert "adam@acmedev" in messages[0]
    assert "Errno" not in messages[0] and "nodename" not in messages[0]
    assert "127.0.0.1" not in messages[0]
    assert "Errno" in caplog.text


def test_a_busy_lookup_says_try_again_and_nothing_more(
    service: FakeService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F22: while the owner's lookup of another host holds their place and a
    job opens on a host name, the job's lookup is refused as busy. The answer
    says to try again; it names neither the host nor whose lookup ran (through
    a binding, the caller is not the owner)."""
    import threading

    import hostlookup

    answer = threading.Event()
    real = socket.getaddrinfo

    def resolver(host: Any, port: Any, *args: Any, **kwargs: Any) -> Any:
        if host == "silent.attacker.example":
            answer.wait(10)
            raise socket.gaierror(socket.EAI_AGAIN, "silent")
        return real(host, port, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", resolver)
    monkeypatch.setattr(
        mp_mod,
        "get_pool",
        lambda server, *, key, **kwargs: MapepirePool(server, **kwargs),
    )
    # The owner's place is held by a lookup older than the half second a
    # lookup of another host waits for it.
    holder = threading.Thread(
        target=lambda: pytest.raises(
            hostlookup.LookupRefused,
            hostlookup.getaddrinfo,
            "silent.attacker.example",
            8076,
            "adam",
        ),
        daemon=True,
    )
    holder.start()
    time.sleep(0.6)
    try:
        app = FastAPI()
        app.include_router(router_mod.connections_router)
        app.add_middleware(_As, principal=ADAM)
        server = TARGET.server.model_copy(update={"host": "ibmi2.example"})
        service.target = replace(TARGET, server=server, owner="adam")
        with TestClient(app) as client:
            env = client.post(
                URL, json={"op": "sql", "statement": "SELECT 1 FROM SYSIBM.SYSDUMMY1"}
            ).json()
    finally:
        answer.set()
        holder.join(5)

    assert env["error"]["code"] == "RUNTIME_MAPEPIRE_UNREACHABLE"
    assert env["error"]["message"] == (
        "Could not open a job on connection adam@acmedev: the server is busy "
        "looking up other addresses; try again in a moment."
    )


# ---------------------------------------------------------------------------
# Explore requests one person may have open at once
# ---------------------------------------------------------------------------


def _held_app(base_middleware: bool = True) -> FastAPI:
    """The route as the app serves it: the response hold outermost and, by
    default, agno's trailing-slash middleware between it and the route. That
    one is a BaseHTTPMiddleware, as agno's auth is (it already sends the last
    body message apart), and it rewrites the path."""
    app = FastAPI()
    app.include_router(router_mod.connections_router)
    app.add_middleware(_As, principal=ADAM)
    if base_middleware:
        app.add_middleware(TrailingSlashMiddleware)
    app.add_middleware(explore_mod.ExploreResponseHold)
    return app


async def _status(client: httpx.AsyncClient, url: str) -> int:
    body = {"op": "sql", "statement": "SELECT 1 FROM SYSIBM.SYSDUMMY1"}
    return (await client.post(url, json=body)).status_code


async def _until(client: httpx.AsyncClient, url: str, status: int) -> None:
    # A guard against hanging, not a timing claim: each poll that is answered
    # carries a 20 MB response, which takes seconds on a busy CI runner.
    deadline = time.monotonic() + 30
    while (got := await _status(client, url)) != status:
        assert time.monotonic() < deadline, f"still {got}, never {status}"
        await asyncio.sleep(0.05)


@pytest.mark.parametrize(
    ("base_middleware", "url"),
    [(True, URL), (True, URL + "/"), (False, URL)],
    ids=["agno-middleware", "trailing-slash", "bare"],
)
async def test_unread_responses_hold_a_persons_explore_places(
    service: FakeService,
    monkeypatch: pytest.MonkeyPatch,
    base_middleware: bool,
    url: str,
) -> None:
    """uvicorn has no write timeout: a response nobody reads stays in the
    server (about 32 MiB at most for explore) until the client hangs up. A
    person's open requests are capped, and each keeps its place until its
    response has been read or its client is gone."""
    wide = FakePool(rows=[{"A": "x" * 400_000}] * 50)  # a 20 MB response
    monkeypatch.setattr(mp_mod, "get_pool", lambda server, **kwargs: wide)
    server = uvicorn.Server(
        uvicorn.Config(
            _held_app(base_middleware),
            host="127.0.0.1",
            port=0,
            lifespan="off",
            log_config=None,
        )
    )
    serving = asyncio.create_task(server.serve())
    unread: list[asyncio.StreamWriter] = []
    try:
        while not server.started:
            await asyncio.sleep(0.01)
        port = server.servers[0].sockets[0].getsockname()[1]
        payload = b'{"op": "sql", "statement": "SELECT 1 FROM SYSIBM.SYSDUMMY1"}'
        request = (
            f"POST {url} HTTP/1.1\r\nHost: api\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(payload)}\r\n\r\n"
        ).encode() + payload
        for _ in range(explore_mod.EXPLORE_REQUESTS_PER_PERSON):
            _, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(request)  # and never read the response
            unread.append(writer)

        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as reader:
            await _until(reader, url, 429)
            unread.pop().transport.abort()  # one client hangs up
            await _until(reader, url, 200)
    finally:
        for writer in unread:
            writer.transport.abort()
        server.should_exit = True
        await serving


def test_every_way_out_gives_the_place_back(
    service: FakeService, pool: FakePool
) -> None:
    """Answered, refused before the connection, refused by the service, or
    failed: none of them keeps a place."""
    outcomes = [
        (None, {"op": "sql", "statement": "SELECT 1 FROM SYSIBM.SYSDUMMY1"}, 200),
        (None, {"op": "describe", "object_name": "NOSCHEMA"}, 200),
        (ConnectionNotFound("gone"), {"op": "schemas"}, 404),
        (RuntimeError("boom"), {"op": "schemas"}, 500),
    ]
    with TestClient(_held_app(), raise_server_exceptions=False) as client:
        for _ in range(explore_mod.EXPLORE_REQUESTS_PER_PERSON + 1):
            for error, body, status in outcomes:
                service.error = error
                assert client.post(URL, json=body).status_code == status

    assert not explore_mod._open


def test_a_person_over_the_limit_is_refused_before_the_connection(
    client: TestClient,
    service: FakeService,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setitem(
        explore_mod._open, ADAM.id, explore_mod.EXPLORE_REQUESTS_PER_PERSON
    )
    caplog.set_level(logging.INFO)

    response = client.post(URL, json={"op": "schemas"})

    assert response.status_code == 429
    assert response.json()["error_id"] == "rate_limited"
    assert service.calls == []
    [record] = _explore_records(caplog)
    assert vars(record)["outcome"] == "rate_limited"


# ---------------------------------------------------------------------------
# A Toolbox connection
# ---------------------------------------------------------------------------


@dataclass
class _ToolboxExplore:
    """What a Toolbox explore asked for: each lease's key and private flag,
    each call's tool and arguments, and the leases it released."""

    leases: list[tuple[Any, bool]] = field(default_factory=list)
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    released: list[Any] = field(default_factory=list)
    rows: list[dict[str, Any]] = field(default_factory=lambda: [{"a": 1}])
    error: Exception | None = None


@pytest.fixture
def toolbox_conn(
    service: FakeService, monkeypatch: pytest.MonkeyPatch
) -> _ToolboxExplore:
    import sources.service as sources_mod
    import toolbox.service as toolbox_service

    seen = _ToolboxExplore()
    shop = SimpleNamespace(
        id=CONN_ID,
        type="postgres",
        name="shop_ro",
        credential_version=2,
        config={"host": "db", "user": "shop_ro", "database": "shop"},
    )
    service.explore_connection = lambda owner, ref: shop  # type: ignore[method-assign]
    monkeypatch.setattr(
        sources_mod,
        "get_sources_service",
        lambda: SimpleNamespace(
            explore_key=lambda c: toolbox_service.ProcessKey(
                "explore", None, None, (("explore", str(c.id), 2),)
            ),
            load=lambda *a, **k: None,
        ),
    )

    class Supervisor:
        def lease(self, key: Any, **kwargs: Any) -> Any:
            seen.leases.append((key, kwargs.get("private", False)))
            return SimpleNamespace(release=lambda: seen.released.append(key))

    def call_on(sup: Any, lease: Any, tool: str, args: dict[str, Any]) -> Any:
        seen.calls.append((tool, args))
        if seen.error is not None:
            raise seen.error
        return seen.rows

    monkeypatch.setattr(toolbox_service, "get_supervisor", lambda: Supervisor())
    monkeypatch.setattr(toolbox_service, "call_on", call_on)
    return seen


def test_a_toolbox_sql_runs_on_the_explore_process(
    post: Post, toolbox_conn: _ToolboxExplore
) -> None:
    toolbox_conn.rows = [{"a": i} for i in range(5)]
    env = post(op="sql", statement="SELECT a FROM t", limit=3)
    assert env["ok"] is True
    assert env["data"] == [{"a": 0}, {"a": 1}, {"a": 2}]
    assert env["meta"] == {
        "ran_as": "shop_ro@db/shop",
        "connection": "shop_ro",
        "via": "explore",
        "truncated": True,
        "rows": 3,
    }
    assert toolbox_conn.calls == [("execute_sql", {"sql": "SELECT a FROM t"})]
    [(key, private)] = toolbox_conn.leases
    assert (key.kind, private) == ("explore", False)
    assert toolbox_conn.released == [key]


def test_a_toolbox_error_is_an_envelope(
    post: Post, toolbox_conn: _ToolboxExplore
) -> None:
    import toolbox.service as toolbox_service

    toolbox_conn.error = toolbox_service.ToolError('relation "t" does not exist')
    env = post(op="sql", statement="SELECT a FROM t")
    assert env["ok"] is False
    assert env["error"] == {
        "code": "RUNTIME_TOOLBOX_ERROR",
        "message": 'relation "t" does not exist',
    }
    assert env["meta"]["via"] == "explore"
    assert len(toolbox_conn.released) == 1


def test_busy_call_slots_are_the_capacity_envelope(
    post: Post, toolbox_conn: _ToolboxExplore
) -> None:
    import toolbox.service as toolbox_service

    toolbox_conn.error = toolbox_service.ToolboxBusy("every call slot is busy")
    env = post(op="sql", statement="SELECT 1")
    assert env["error"] == {
        "code": "RUNTIME_TOOLBOX_AT_CAPACITY",
        "message": "every call slot is busy",
    }
    assert len(toolbox_conn.released) == 1


@pytest.mark.parametrize(
    ("body", "status", "error_id"),
    [
        ({"op": "describe", "object_name": "PUBLIC.T"}, 400, "explore_ibmi_only"),
        ({"op": "services"}, 400, "explore_ibmi_only"),
        (
            {"op": "columns", "schema_name": "public", "table_name": "t;--"},
            422,
            "invalid_identifier",
        ),
        (
            {
                "op": "tool",
                "tool": "top",
                "definition": {"type": "mysql-sql", "description": "x"},
                "source_type": "mysql",
            },
            400,
            "source_type_mismatch",
        ),
    ],
)
def test_toolbox_explore_refusals(
    client: TestClient,
    toolbox_conn: _ToolboxExplore,
    body: dict[str, Any],
    status: int,
    error_id: str,
) -> None:
    response = client.post(URL, json=body)
    assert (response.status_code, response.json()["error_id"]) == (status, error_id)
    assert toolbox_conn.leases == []


def test_a_toolbox_tool_runs_on_a_process_of_its_own(
    post: Post, toolbox_conn: _ToolboxExplore
) -> None:
    definition = {
        "type": "postgres-sql",
        "source": "shop",
        "description": "Top customers.",
        "statement": "SELECT 1 AS a",
    }
    env = post(
        op="tool",
        tool="top",
        definition=definition,
        source_type="postgres",
        parameters={"n": 1},
    )
    assert env["ok"] is True and env["data"] == [{"a": 1}]
    [(key, private)] = toolbox_conn.leases
    assert (key.kind, private) == ("tool", True)
    assert toolbox_conn.calls == [("top", {"n": 1})]

    env = post(
        op="tool",
        tool="top",
        definition={**definition, "confirm": True},
        source_type="postgres",
    )
    assert env["ok"] is False
    assert env["error"]["code"] == "PREFLIGHT_READ_ONLY_VIOLATION"
    assert len(toolbox_conn.leases) == 1


def test_a_tool_op_sends_tools_or_a_definition(client: TestClient) -> None:
    response = client.post(URL, json={"op": "tool", "tool": "top"})
    assert response.status_code == 422


def test_explore_runs_its_blocking_steps_on_its_own_threads(
    post: Post, toolbox_conn: _ToolboxExplore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Slow explore calls must not hold asyncio's default executor, which
    agents' Toolbox calls use for their lease and call steps."""
    import threading

    import toolbox.service as toolbox_service

    threads: list[str] = []

    def call_on(sup: Any, lease: Any, tool: str, args: dict[str, Any]) -> Any:
        threads.append(threading.current_thread().name)
        return []

    monkeypatch.setattr(toolbox_service, "call_on", call_on)
    env = post(op="sql", statement="SELECT 1")
    assert env["ok"] is True
    assert threads and all(name.startswith("explore") for name in threads)
