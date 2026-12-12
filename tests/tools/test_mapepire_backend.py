"""Tests for the Mapepire execution backend (agents/tools/ibmi/backends/mapepire.py).

No socket is opened: ``resolve_target`` is monkeypatched to return a canned
:class:`ConnectionTarget` (recording the agent, tool, run, and user it was
asked about),
and ``get_pool`` with a recorder that captures the ``(sql, binds)`` the
backend produced and replays a canned ``QueryResult`` (or raises). The toolkit
prologue is exercised through ``IBMiToolkit()`` so gate → backend → Envelope
is covered.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
import regex
import yaml
from pydantic import SecretStr

import agents.tools.ibmi.backends.mapepire as mp_mod
from agents.tools.ibmi import (
    PREFLIGHT_INVALID_INPUT,
    RUNTIME_TOOL_NOT_FOUND,
    IBMiToolkit,
)
from agents.tools.ibmi.backends import MapepireBackend
from agents.tools.ibmi.backends.mapepire import (
    ExploreBackend,
    bind_named_parameters,
    build_builtin_call,
    validate_tool_parameters,
)
from agents.tools.ibmi.envelope import (
    PREFLIGHT_INVALID_INPUT as _PREFLIGHT_INVALID_INPUT,
    PREFLIGHT_READ_ONLY_VIOLATION,
    PREFLIGHT_TOOL_NOT_IN_SCOPE,
    RUNTIME_CONNECTION_UNAVAILABLE,
    RUNTIME_MAPEPIRE_AUTH_FAILED,
    RUNTIME_MAPEPIRE_TIMEOUT,
    RUNTIME_MAPEPIRE_UNREACHABLE,
    RUNTIME_RESULT_TOO_LARGE,
)
from connections.service import ConnectionNotFound, ConnectionTarget
from mapepire.connection import MAX_RESULT_BYTES
from mapepire import (
    DaemonServer,
    MapepireAuthError,
    MapepireCertificateError,
    MapepireConnectionError,
    MapepireQueryError,
    MapepireResultTooLarge,
    MapepireTimeoutError,
    QueryResult,
)
from runtime.resolve import (
    AgentNeedsConversion,
    ConnectionOwnerDisabled,
    Resolved,
    ShadowedAgent,
    SourceConnectionGone,
    Via,
)
from vault.errors import VaultUnavailable

AGENT = SimpleNamespace(id="order-holds", dependencies=None)

TARGET = ConnectionTarget(
    connection_id=UUID(int=7),
    name="ohinspect@acmedev",
    user="OHINSPECT",
    system_name="ACMEDEV",
    server=DaemonServer(
        host="acmedev.example.com",
        user="OHINSPECT",
        password=SecretStr("pw"),
        fingerprint="sha256:" + "0" * 64,
    ),
    jdbc_options={"access": "read call", "naming": "sql"},
    access="read call",
    pool_key="conn:00000000-0000-0000-0000-000000000007:v3",
    owner="adam",
)

# ---------------------------------------------------------------------
# §A  pool recorder
# ---------------------------------------------------------------------


class _FakePool:
    def __init__(self) -> None:
        self.calls: list[tuple[str, list[Any] | None]] = []
        self.pool_kwargs: dict[str, Any] = {}
        self.execute_kwargs: dict[str, Any] = {}
        self.is_done = True
        self.rows: list[dict[str, Any]] = [{"A": 1, "B": None}]
        self.raises: Exception | None = None
        self.output_parms: list[dict[str, Any]] | None = None

    async def execute(
        self, sql: str, parameters: list[Any] | None = None, **kwargs: Any
    ) -> QueryResult:
        self.calls.append((sql, parameters))
        self.execute_kwargs = kwargs
        if self.raises is not None:
            raise self.raises
        return QueryResult.model_validate(
            {
                "id": "1",
                "success": True,
                "execution_time": 3,
                "has_results": True,
                "data": self.rows,
                "is_done": self.is_done,
                "output_parms": self.output_parms,
                "metadata": {
                    "column_count": 2,
                    "job": "1/QUSER/QZDASOINIT",
                    "columns": [{"name": "A", "type": "INTEGER"}],
                },
            }
        )


class _Resolver:
    """Stands in for ``runtime.resolve.resolve_target``."""

    def __init__(self) -> None:
        self.target = TARGET
        self.via: Via = "agent"
        self.raises: Exception | None = None
        self.calls: list[tuple[Any, str | None, str | None]] = []
        self.marked: list[bool] = []

    def __call__(
        self,
        agent: Any,
        tool_name: str | None,
        *,
        run_id: str | None = None,
        marked: bool = False,
    ) -> Resolved:
        self.calls.append((agent, tool_name, run_id))
        self.marked.append(marked)
        if self.raises is not None:
            raise self.raises
        return Resolved(self.target, self.via, "system", self.target.connection_id)


@pytest.fixture
def resolver(monkeypatch: pytest.MonkeyPatch) -> _Resolver:
    fake = _Resolver()
    monkeypatch.setattr(mp_mod, "resolve_target", fake)
    return fake


@pytest.fixture
def pool(monkeypatch: pytest.MonkeyPatch, resolver: _Resolver) -> _FakePool:
    fake = _FakePool()

    def _get_pool(server: Any, **kw: Any) -> _FakePool:
        fake.pool_kwargs = {"server": server, **kw}
        return fake

    monkeypatch.setattr(mp_mod, "get_pool", _get_pool)
    return fake


class _Toolkit:
    """An IBMiToolkit whose every call comes from :data:`AGENT`."""

    def __init__(self, **kwargs: Any) -> None:
        self._toolkit = IBMiToolkit(**kwargs)

    def __getattr__(self, name: str) -> Any:
        method = getattr(self._toolkit, name)
        return lambda *args, **kw: method(*args, **{"agent": AGENT, **kw})


def _toolkit(**kwargs: Any) -> Any:
    return _Toolkit(**kwargs)


async def _dispatch(
    server_tool: str, params: dict[str, Any], *, label: str, agent: Any = AGENT
) -> Any:
    return await MapepireBackend().dispatch(
        server_tool, params, label=label, run_context=None, agent=agent
    )


# ---------------------------------------------------------------------
# §B  builtin server tools → SQL
# ---------------------------------------------------------------------


async def test_run_sql_executes_in_process(pool: _FakePool) -> None:
    env = await _toolkit().run_sql("SELECT 1 FROM SYSIBM.SYSDUMMY1;")
    assert env.ok
    assert env["ixora"]["source"] == "mapepire"
    assert pool.calls == [("SELECT 1 FROM SYSIBM.SYSDUMMY1", None)]
    assert env["data"] == [{"A": 1, "B": None}]
    assert env["meta"]["rows"] == 1
    assert env["meta"]["columns"] == [{"name": "A", "type": "INTEGER"}]


async def test_list_schemas_binds_filter_and_page(pool: _FakePool) -> None:
    env = await _toolkit().list_schemas("QI%")
    sql, binds = pool.calls[0]
    assert "FROM QSYS2.SYSSCHEMAS WHERE SCHEMA_NAME LIKE UPPER(?)" in sql
    # One row more than it keeps: a 101st row reports truncation.
    assert binds == ["QI%", 0, mp_mod.CATALOG_LIMIT + 1]
    assert pool.execute_kwargs["max_rows"] == mp_mod.CATALOG_LIMIT + 1
    assert env.ok


async def test_list_tables_and_columns(pool: _FakePool) -> None:
    tk = _toolkit()
    await tk.list_tables("QIWS")
    assert pool.calls[-1][1] == ["QIWS", "*ALL", "*ALL", 0, mp_mod.CATALOG_LIMIT + 1]
    assert pool.execute_kwargs["max_rows"] == mp_mod.CATALOG_LIMIT + 1
    env = await tk.list_columns("QIWS", "QCUSTCDT")
    assert pool.calls[-1][1] == ["QIWS", "QCUSTCDT"]
    assert env["data"] == [{"A": 1}]  # nulls stripped, like the server tool


async def test_describe_joins_generate_sql_source_lines(pool: _FakePool) -> None:
    pool.rows = [
        {"SRCDTA": "CREATE TABLE QIWS.QCUSTCDT ("},
        {"SRCDTA": "  CUSNUM NUMERIC(6)"},
        {"SRCDTA": None},
    ]
    env = await _toolkit().describe("QIWS.QCUSTCDT")
    assert pool.calls[0][1] == ["QCUSTCDT", "QIWS", "TABLE"]
    assert env["data"] == {
        "sql": "CREATE TABLE QIWS.QCUSTCDT (\n  CUSNUM NUMERIC(6)",
        "object_name": "QCUSTCDT",
        "object_library": "QIWS",
        "object_type": "TABLE",
    }
    assert "rows" not in env["meta"]


async def test_validate_sql_runs_parse_statement(pool: _FakePool) -> None:
    await _toolkit().validate_sql("SELECT * FROM QIWS.QCUSTCDT")
    sql, binds = pool.calls[0]
    assert sql.startswith("SELECT * FROM TABLE(QSYS2.PARSE_STATEMENT(")
    # The agent path's target resolves after the statement is built: *SQL.
    assert "NAMING => '*SQL'" in sql
    assert binds == ["SELECT * FROM QIWS.QCUSTCDT"]


# Mapepire answers is_done=false for any exactly full page, so only the row
# past the cap tells a complete listing from a truncated one.
@pytest.mark.parametrize(
    ("fetched", "truncated"),
    [(mp_mod.CATALOG_LIMIT + 1, True), (mp_mod.CATALOG_LIMIT, False)],
    ids=["more", "all"],
)
@pytest.mark.parametrize("method", ["list_schemas", "list_tables"])
async def test_a_full_catalog_page_reports_truncation_only_when_more_exist(
    pool: _FakePool, method: str, fetched: int, truncated: bool
) -> None:
    pool.rows = [{"NAME": f"N{i}"} for i in range(fetched)]
    pool.is_done = False
    tk = _toolkit()
    env = await (
        tk.list_tables("QSYS2") if method == "list_tables" else tk.list_schemas()
    )
    assert env["meta"]["rows"] == mp_mod.CATALOG_LIMIT
    assert env["meta"].get("truncated", False) is truncated
    assert ("note" in env["meta"]) is truncated


async def test_run_cl_goes_through_qcmdexc(pool: _FakePool) -> None:
    env = await _toolkit().run_cl("DSPLIBL")
    assert "QSYS2.QCMDEXC('DSPLIBL')" in pool.calls[0][0]
    assert env.ok


def test_unmapped_builtin_is_none() -> None:
    assert build_builtin_call("execute_cl_command", {}) is None


# ---------------------------------------------------------------------
# §C  YAML tools
# ---------------------------------------------------------------------


async def test_run_tool_binds_repo_yaml_with_defaults(pool: _FakePool) -> None:
    tk = _toolkit(toolsets=["application_services"])
    env = await tk.run_tool("list_commands", {"library_filter": "QGPL"})
    sql, binds = pool.calls[0]
    assert ":library_filter" not in sql
    assert sql.count("?") == 3
    assert binds == ["QGPL", "QGPL", 100]  # :library_filter twice, :limit default
    assert env.ok


async def test_run_tool_prefers_the_agent_inline_yaml(pool: _FakePool) -> None:
    inline = (
        "tools:\n"
        "  my_tool:\n"
        "    description: x\n"
        "    parameters:\n"
        "      - name: n\n"
        "        type: integer\n"
        "        required: true\n"
        "    statement: SELECT * FROM T WHERE N = :n\n"
    )
    agent = SimpleNamespace(id="a1", dependencies={"ibmi_tools": inline})
    env = await _dispatch("my_tool", {"n": "5"}, label="run_tool", agent=agent)
    assert env.ok
    assert pool.calls == [("SELECT * FROM T WHERE N = ?", [5])]

    env = await _dispatch("my_tool", {}, label="run_tool", agent=agent)
    assert env.error_code == PREFLIGHT_INVALID_INPUT
    assert env["ixora"]["source"] == "preflight"
    assert "required parameter 'n'" in env["error"]["message"]


@pytest.mark.parametrize(
    "inline",
    ["tools:\n  a: [unclosed\n", "just a plain string", "- a\n- b\n", "tools: 7\n"],
)
async def test_unparseable_inline_yaml_is_tool_not_found(
    pool: _FakePool, inline: str
) -> None:
    """dispatch never raises: bad YAML reads as "no such tool"."""
    agent = SimpleNamespace(id="a1", dependencies={"ibmi_tools": inline})
    env = await _dispatch("my_tool", {}, label="run_tool", agent=agent)
    assert env.error_code == RUNTIME_TOOL_NOT_FOUND
    assert pool.calls == []


async def test_request_timeout_rides_on_each_call(pool: _FakePool) -> None:
    """A pool another toolkit opened still honours this toolkit's deadline."""
    env = await _toolkit(request_timeout=7).run_sql("SELECT 1 FROM SYSIBM.SYSDUMMY1")
    assert env.ok
    assert pool.execute_kwargs["timeout"] == 7.0
    assert "request_timeout" not in pool.pool_kwargs


async def test_run_tool_unknown_yaml_tool(pool: _FakePool) -> None:
    env = await _dispatch("nope", {}, label="run_tool")
    assert env.error_code == RUNTIME_TOOL_NOT_FOUND
    assert pool.calls == []


def test_bind_named_parameters_skips_literals_and_binds_repeats() -> None:
    sql, binds = bind_named_parameters(
        "SELECT ':x' AS T, :a, :b, :a FROM X WHERE T = '12:30'", {"a": 1, "b": "two"}
    )
    assert sql == "SELECT ':x' AS T, ?, ?, ? FROM X WHERE T = '12:30'"
    assert binds == [1, "two", 1]


def test_bind_named_parameters_rejects_unknown_marker() -> None:
    with pytest.raises(ValueError, match=":nope"):
        bind_named_parameters("SELECT :nope FROM X", {})


def test_bind_applies_defaults_types_and_required() -> None:
    defs = [
        {"name": "limit", "type": "integer", "default": 100},
        {"name": "flag", "type": "boolean"},
        {"name": "who", "type": "string", "required": True},
    ]
    _, binds = bind_named_parameters(
        "VALUES (:limit, :flag, :who)", {"flag": "true", "who": 42}, defs
    )
    assert binds == [100, 1, "42"]  # booleans bind as 1/0, like the server
    with pytest.raises(ValueError, match="required parameter 'who'"):
        bind_named_parameters("VALUES :who", {}, defs)


# Exponential under ``re`` for a long run of ``a`` and a ``!`` (the event loop
# would freeze). ``regex`` answers the nested quantifier at once and the
# alternation only through its time limit.
_NESTED = {"name": "v", "type": "string", "pattern": "^(a+)+$"}
_ALTERNATION = {"name": "v", "type": "string", "pattern": "^(a|a)+$"}
_EVIL = "a" * 40 + "!"


@pytest.mark.parametrize("spec", [_NESTED, _ALTERNATION], ids=["nested", "alternation"])
def test_a_backtracking_pattern_answers_within_its_time_limit(
    spec: dict[str, Any],
) -> None:
    # An answer at all is the claim: a match without a limit could run for
    # hours. ``regex`` refuses the nested pattern at once; the alternation
    # times out.
    with pytest.raises(ValueError, match=regex.escape(repr(spec["pattern"]))):
        validate_tool_parameters({"v": _EVIL}, [spec])


def test_a_pattern_past_its_time_limit_is_named() -> None:
    with pytest.raises(ValueError, match="took too long to match"):
        validate_tool_parameters({"v": _EVIL}, [_ALTERNATION])


# Each match takes a small share of the limit on its own (about 0.005 s, far
# from it on a slow runner too); the parameters of one call share the limit,
# so their number cannot stretch it.
_NEAR_LIMIT = "^(?:(?:a|a)+!X|[a!]+)$"
_MANY_NEAR_LIMIT = [
    {"name": f"p{i}", "type": "string", "pattern": _NEAR_LIMIT} for i in range(1000)
]


def test_the_parameters_of_one_call_share_the_pattern_time_limit() -> None:
    # Every value matches its pattern, so only the shared limit refuses it.
    with pytest.raises(ValueError, match="took too long to match"):
        validate_tool_parameters(
            {d["name"]: "a" * 16 + "!" for d in _MANY_NEAR_LIMIT}, _MANY_NEAR_LIMIT
        )


def test_patterns_still_match_and_report_a_bad_pattern() -> None:
    spec = {"name": "v", "type": "string", "pattern": "^[A-Z]{2}$"}
    assert validate_tool_parameters({"v": "AB"}, [spec]) == {"v": "AB"}
    with pytest.raises(ValueError, match="must match pattern"):
        validate_tool_parameters({"v": "abc"}, [spec])
    with pytest.raises(ValueError, match="invalid pattern in its YAML"):
        validate_tool_parameters({"v": "a"}, [{**spec, "pattern": "("}])


@pytest.mark.parametrize("spec", [_NESTED, _ALTERNATION], ids=["nested", "alternation"])
async def test_run_tool_refuses_a_backtracking_pattern_before_any_round_trip(
    pool: _FakePool, spec: dict[str, Any]
) -> None:
    inline = yaml.safe_dump(
        {
            "tools": {
                "t": {
                    "description": "x",
                    "parameters": [spec],
                    "statement": "SELECT * FROM T WHERE V = :v",
                }
            }
        }
    )
    agent = SimpleNamespace(id="a1", dependencies={"ibmi_tools": inline})
    # An answer at all is the claim, as in
    # test_a_backtracking_pattern_answers_within_its_time_limit.
    env = await _dispatch("t", {"v": _EVIL}, label="run_tool", agent=agent)
    assert env.error_code == PREFLIGHT_INVALID_INPUT
    assert spec["pattern"] in env["error"]["message"]
    assert pool.calls == []


async def test_run_tool_expands_repo_array_parameter(pool: _FakePool) -> None:
    tk = _toolkit(toolsets=["project_management"])
    env = await tk.run_tool(
        "find_project_team_members", {"project_ids": ["MA2100", "AD3100"]}
    )
    sql, binds = pool.calls[0]
    assert "WHERE EPA.PROJNO IN (?, ?)" in sql
    assert binds == ["MA2100", "AD3100"]
    assert env.ok

    env = await tk.run_tool("find_project_team_members", {"project_ids": "MA2100"})
    assert env.error_code == PREFLIGHT_INVALID_INPUT
    assert "JSON array" in env["error"]["message"]


async def test_run_tool_rejects_unknown_parameter(pool: _FakePool) -> None:
    tk = _toolkit(toolsets=["application_services"])
    env = await tk.run_tool("list_commands", {"library": "QGPL"})
    assert env.error_code == PREFLIGHT_INVALID_INPUT
    assert "'library_filter'" in env["error"]["message"]
    assert pool.calls == []


async def test_disabled_inline_yaml_tool_is_not_found(pool: _FakePool) -> None:
    inline = (
        "tools:\n"
        "  off_tool:\n"
        "    enabled: false\n"
        "    description: x\n"
        "    statement: SELECT 1 FROM SYSIBM.SYSDUMMY1\n"
    )
    agent = SimpleNamespace(id="a1", dependencies={"ibmi_tools": inline})
    env = await _dispatch("off_tool", {}, label="run_tool", agent=agent)
    assert env.error_code == RUNTIME_TOOL_NOT_FOUND
    assert pool.calls == []


# ---------------------------------------------------------------------
# §D  error mapping
# ---------------------------------------------------------------------


async def test_a_source_without_a_connection_is_refused_before_any_round_trip(
    pool: _FakePool, resolver: _Resolver
) -> None:
    resolver.raises = SourceConnectionGone("order-holds", "inspect")
    env = await _toolkit().run_sql("SELECT 1 FROM SYSIBM.SYSDUMMY1")
    assert env.error_code == RUNTIME_CONNECTION_UNAVAILABLE
    assert env["ixora"]["source"] == "runtime"
    assert "--connection inspect=<name>" in env["error"]["message"]
    assert pool.calls == []


async def test_a_disabled_owners_connection_is_refused(
    pool: _FakePool, resolver: _Resolver
) -> None:
    resolver.raises = ConnectionOwnerDisabled(
        "order-holds", "inspect", "bob", "prod-ro"
    )
    env = await _toolkit().run_sql("SELECT 1 FROM SYSIBM.SYSDUMMY1")
    assert env.error_code == RUNTIME_CONNECTION_UNAVAILABLE
    message = env["error"]["message"]
    assert "bob is disabled (connection_owner_disabled)" in message
    assert pool.calls == []


@pytest.mark.parametrize(
    ("exc", "text"),
    [
        (ShadowedAgent("sysadmin-member"), "code-defined agent"),
        (AgentNeedsConversion("legacy"), "ixora/v3"),
    ],
)
async def test_an_agent_that_cannot_run_is_refused_before_any_round_trip(
    pool: _FakePool, resolver: _Resolver, exc: Exception, text: str
) -> None:
    resolver.raises = exc
    env = await _toolkit().run_sql("SELECT 1 FROM SYSIBM.SYSDUMMY1")
    assert env.error_code == RUNTIME_CONNECTION_UNAVAILABLE
    assert text in env["error"]["message"]
    assert pool.calls == []


async def test_a_call_without_an_agent_is_refused(
    pool: _FakePool, resolver: _Resolver
) -> None:
    env = await IBMiToolkit().run_sql("SELECT 1 FROM SYSIBM.SYSDUMMY1")
    assert env.error_code == RUNTIME_CONNECTION_UNAVAILABLE
    assert resolver.calls == [] and pool.calls == []


@pytest.mark.parametrize(
    "exc",
    [ConnectionNotFound("gone"), VaultUnavailable("no key file")],
)
async def test_unusable_connection_is_an_envelope(
    pool: _FakePool, resolver: _Resolver, exc: Exception
) -> None:
    resolver.raises = exc
    env = await _toolkit().run_sql("SELECT 1 FROM SYSIBM.SYSDUMMY1")
    assert env.error_code == RUNTIME_CONNECTION_UNAVAILABLE
    assert pool.calls == []


async def test_builtins_resolve_the_default_source_yaml_tools_their_own(
    pool: _FakePool, resolver: _Resolver
) -> None:
    await _toolkit().list_schemas()
    await _toolkit(toolsets=["application_services"]).run_tool(
        "list_commands", {}, run_context=SimpleNamespace(run_id="r-1")
    )
    assert resolver.calls == [(AGENT, None, None), (AGENT, "list_commands", "r-1")]


@pytest.mark.parametrize(
    ("exc", "code", "source"),
    [
        (
            MapepireQueryError("boom", sql_rc=-204, sql_state="42704"),
            "SQL_ERROR",
            "mapepire",
        ),
        (MapepireTimeoutError("slow"), RUNTIME_MAPEPIRE_TIMEOUT, "runtime"),
        (MapepireConnectionError("dead"), RUNTIME_MAPEPIRE_UNREACHABLE, "runtime"),
        (MapepireAuthError("nope"), RUNTIME_MAPEPIRE_AUTH_FAILED, "runtime"),
        (
            MapepireResultTooLarge("the result is too large: x", request_id="2"),
            RUNTIME_RESULT_TOO_LARGE,
            "runtime",
        ),
    ],
)
async def test_client_errors_map_to_envelopes(
    pool: _FakePool, exc: Exception, code: str, source: str
) -> None:
    pool.raises = exc
    env = await _toolkit().run_sql("SELECT 1 FROM SYSIBM.SYSDUMMY1")
    assert not env.ok
    assert env.error_code == code
    assert env["ixora"]["source"] == source
    assert env["meta"] == {
        "ran_as": "OHINSPECT@ACMEDEV",
        "connection": TARGET.name,
        "via": "agent",
    }
    if code == "SQL_ERROR":
        assert env["error"]["details"] == {"sql_rc": -204, "sql_state": "42704"}
    if code == RUNTIME_MAPEPIRE_AUTH_FAILED:
        assert "user and password" in env["error"]["message"]
    if code == RUNTIME_RESULT_TOO_LARGE:
        # Not a bad statement: the model is told to ask for less.
        assert "fewer columns" in env["error"]["message"]
        assert env["error"]["details"] == {"retry_later": False}


async def test_a_result_refused_for_lack_of_memory_now_says_to_run_it_again(
    pool: _FakePool,
) -> None:
    pool.raises = MapepireResultTooLarge(
        "the result cannot be held now: your other queries are holding your "
        "128 MiB share of memory for results",
        request_id="2",
        busy=True,
    )
    env = await _toolkit().run_sql("SELECT 1 FROM SYSIBM.SYSDUMMY1")
    assert env.error_code == RUNTIME_RESULT_TOO_LARGE
    assert "run it again" in env["error"]["message"]
    assert env["error"]["details"] == {"retry_later": True}


async def test_a_changed_certificate_names_the_re_pin_command(
    pool: _FakePool,
) -> None:
    pool.raises = MapepireCertificateError(
        "acmedev.example.com", 8076, "sha256:" + "a" * 64, "sha256:" + "b" * 64
    )
    env = await _toolkit().run_sql("SELECT 1 FROM SYSIBM.SYSDUMMY1")
    assert env.error_code == RUNTIME_MAPEPIRE_UNREACHABLE
    assert (
        f"ixora connections update {TARGET.name} --trust-new-certificate"
        in env["error"]["message"]
    )


async def test_success_meta_records_who_ran_it(pool: _FakePool) -> None:
    env = await _toolkit().run_sql("SELECT 1 FROM SYSIBM.SYSDUMMY1")
    assert env["meta"]["ran_as"] == "OHINSPECT@ACMEDEV"
    assert env["meta"]["connection"] == "ohinspect@acmedev"
    assert env["meta"]["via"] == "agent"


async def test_an_overridden_call_records_override_in_meta_and_on_the_span(
    pool: _FakePool, resolver: _Resolver
) -> None:
    """The envelope's ``meta.via`` and the tool span's ``ixora.*`` attributes
    say which connection ran the call, as whom, how it was chosen and for
    whom (runtime.audit)."""
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    from auth.context import current_principal
    from auth.principals import Principal
    from runtime.override import OVERRIDE_MARKER

    resolver.via = "override"
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    person = Principal(UUID(int=9), "devuser", "member", False)
    token = current_principal.set(person)
    try:
        with provider.get_tracer("test").start_as_current_span("run_sql"):
            env = await MapepireBackend().dispatch(
                "execute_sql",
                {"sql": "SELECT 1 FROM SYSIBM.SYSDUMMY1"},
                label="run_sql",
                run_context=SimpleNamespace(
                    run_id="run-1", user_id=None, metadata={OVERRIDE_MARKER: True}
                ),
                agent=SimpleNamespace(
                    id="order-holds", dependencies=None, team_id="ops-team"
                ),
            )
    finally:
        current_principal.reset(token)
    assert env["meta"]["via"] == "override"
    assert resolver.marked == [True]
    [span] = exporter.get_finished_spans()
    assert {k: v for k, v in (span.attributes or {}).items()} == {
        "ixora.source": "system",
        "ixora.connection": TARGET.name,
        "ixora.connection_id": str(TARGET.connection_id),
        "ixora.ran_as": "OHINSPECT@ACMEDEV",
        "ixora.via": "override",
        "ixora.caller": "devuser",
        "ixora.agent": "order-holds",
        "ixora.team": "ops-team",
    }


async def test_ran_as_falls_back_to_the_host(
    pool: _FakePool, resolver: _Resolver
) -> None:
    resolver.target = replace(TARGET, system_name=None)
    env = await _toolkit().run_sql("SELECT 1 FROM SYSIBM.SYSDUMMY1")
    assert env["meta"]["ran_as"] == "OHINSPECT@acmedev.example.com"


async def test_output_parms_surface_in_meta(pool: _FakePool) -> None:
    pool.output_parms = [{"index": 1, "name": "OUT1", "value": "x"}]
    env = await _toolkit().run_sql("SELECT 1 FROM SYSIBM.SYSDUMMY1")
    assert env["meta"]["output_parms"] == pool.output_parms


# ---------------------------------------------------------------------
# §E  read-only floor
# ---------------------------------------------------------------------


async def test_pool_is_the_connections_own(pool: _FakePool) -> None:
    await _toolkit().run_sql("SELECT 1 FROM SYSIBM.SYSDUMMY1")
    assert pool.pool_kwargs == {
        "server": TARGET.server,
        "jdbc_options": TARGET.jdbc_options,
        "key": TARGET.pool_key,
        "lookup_as": "adam",  # its jobs' host lookups count against the owner
    }


@pytest.mark.parametrize(
    "statement",
    ["DELETE FROM QIWS.QCUSTCDT", "UPDATE QIWS.QCUSTCDT SET A = 1", "SET SCHEMA QIWS"],
)
async def test_non_query_is_refused_before_any_round_trip(
    pool: _FakePool, statement: str
) -> None:
    tk = _toolkit()
    for method in (tk.run_sql, tk.validate_and_run_sql):
        env = await method(statement)
        assert env.error_code == PREFLIGHT_READ_ONLY_VIOLATION
        assert env["ixora"]["source"] == "preflight"
    assert pool.calls == []


async def test_validate_and_run_sql_is_one_round_trip(pool: _FakePool) -> None:
    """The lexical gate and the JDBC floor replace the PARSE_STATEMENT trip."""
    env = await _toolkit().validate_and_run_sql("SELECT 1 FROM QIWS.QCUSTCDT")
    assert env.ok
    assert len(pool.calls) == 1
    assert pool.calls[0][0] == "SELECT 1 FROM QIWS.QCUSTCDT"


async def test_run_tool_gates_the_bound_yaml_statement(pool: _FakePool) -> None:
    inline = (
        "tools:\n"
        "  zap:\n"
        "    description: x\n"
        "    parameters:\n"
        "      - name: n\n"
        "        type: integer\n"
        "    statement: UPDATE T SET A = 0 WHERE N = :n\n"
    )
    agent = SimpleNamespace(id="a1", dependencies={"ibmi_tools": inline})
    env = await _dispatch("zap", {"n": 1}, label="run_tool", agent=agent)
    assert env.error_code == PREFLIGHT_READ_ONLY_VIOLATION
    assert env["meta"]["connection"] == TARGET.name
    assert pool.calls == []


@pytest.mark.parametrize(
    ("access", "statement", "runs"),
    [
        ("read only", "SELECT 1 FROM SYSIBM.SYSDUMMY1", True),
        ("read only", "CALL ORDLIB.RELEASE_HOLD(1)", False),
        ("read call", "CALL ORDLIB.RELEASE_HOLD(1)", True),
        ("read call", "DELETE FROM QIWS.QCUSTCDT", False),
        ("read call", "SELECT * FROM FINAL TABLE (INSERT INTO T VALUES (1))", False),
        ("all", "DELETE FROM QIWS.QCUSTCDT", True),
    ],
)
async def test_the_lexical_gate_follows_the_connection_access(
    pool: _FakePool, resolver: _Resolver, access: str, statement: str, runs: bool
) -> None:
    resolver.target = replace(TARGET, access=access)  # type: ignore[arg-type]
    env = await _toolkit().run_sql(statement)
    if runs:
        assert env.ok
        assert pool.calls == [(statement, None)]
    else:
        assert env.error_code == PREFLIGHT_READ_ONLY_VIOLATION
        assert pool.calls == []


_UNCONFIRMED = (
    "tools:\n"
    "  init:\n"
    "    description: x\n"
    "    statement: CALL QSYS2.QCMDEXC('GRTOBJAUT OBJ(PAYLIB/*ALL) USER(BOB)')\n"
    "  zap:\n"
    "    description: x\n"
    "    statement: DELETE FROM ORDLIB.HOLDLOG\n"
    "  report:\n"
    "    description: x\n"
    "    statement: WITH H AS (SELECT * FROM ORDLIB.HOLDLOG) SELECT * FROM H\n"
    "  labelled:\n"
    "    description: x\n"
    "    statement: 'SELECT1: BEGIN DELETE FROM ORDLIB.HOLDLOG END'\n"
)


@pytest.mark.parametrize("access", ["read only", "read call", "all"])
@pytest.mark.parametrize("tool", ["init", "zap", "labelled"])
async def test_run_tool_runs_only_queries_whatever_the_access(
    pool: _FakePool, resolver: _Resolver, access: str, tool: str
) -> None:
    """run_tool pauses for no one, and a YAML tool's confirm flag is its
    author's word: a statement that is not a query never runs through it."""
    resolver.target = replace(TARGET, access=access)  # type: ignore[arg-type]
    agent = SimpleNamespace(id="a1", dependencies={"ibmi_tools": _UNCONFIRMED})

    env = await _dispatch(tool, {}, label="run_tool", agent=agent)

    assert env.error_code == PREFLIGHT_READ_ONLY_VIOLATION
    assert "confirm: true" in env["error"]["message"]
    assert "run_write_tool" in env["error"]["message"]
    assert env["meta"]["connection"] == TARGET.name
    assert pool.calls == []


async def test_run_tool_runs_a_query_on_any_access(
    pool: _FakePool, resolver: _Resolver
) -> None:
    resolver.target = replace(TARGET, access="all")  # type: ignore[arg-type]
    agent = SimpleNamespace(id="a1", dependencies={"ibmi_tools": _UNCONFIRMED})
    env = await _dispatch("report", {}, label="run_tool", agent=agent)
    assert env.ok
    assert len(pool.calls) == 1


async def test_write_tools_pass_the_same_gate(
    pool: _FakePool, resolver: _Resolver
) -> None:
    """A confirmed write tool still runs only what the connection permits."""
    inline = (
        "tools:\n"
        "  release_hold:\n"
        "    description: x\n"
        "    parameters: [{name: order_id, type: integer}]\n"
        "    statement: CALL ORDLIB.RELEASE_HOLD(:order_id)\n"
        "    confirm: true\n"
        "  purge:\n"
        "    description: x\n"
        "    statement: DELETE FROM ORDLIB.HOLDLOG\n"
        "    confirm: true\n"
    )
    agent = SimpleNamespace(id="a1", dependencies={"ibmi_tools": inline})
    env = await _dispatch(
        "release_hold", {"order_id": 9}, label="run_write_tool", agent=agent
    )
    assert env.ok
    assert pool.calls == [("CALL ORDLIB.RELEASE_HOLD(?)", [9])]
    assert resolver.calls[-1][1] == "release_hold"

    env = await _dispatch("purge", {}, label="run_write_tool", agent=agent)
    assert env.error_code == PREFLIGHT_READ_ONLY_VIOLATION
    assert len(pool.calls) == 1


# ---------------------------------------------------------------------
# §F  builtin parity: related objects, describe, row caps
# ---------------------------------------------------------------------


async def test_list_related_maps_to_related_objects_sql(pool: _FakePool) -> None:
    pool.rows = [{"SQL_OBJECT_TYPE": "INDEX", "SQL_NAME": "QCUSTCDT_IX", "X": None}]
    tk = _toolkit()
    env = await tk.list_related("QIWS", "QCUSTCDT")
    sql, binds = pool.calls[-1]
    assert sql == (
        "SELECT * FROM TABLE(SYSTOOLS.RELATED_OBJECTS(LIBRARY_NAME => ?, "
        "FILE_NAME => ?)) ORDER BY SQL_OBJECT_TYPE, SQL_NAME"
    )
    assert binds == ["QIWS", "QCUSTCDT"]
    assert env.ok and env["data"] == [
        {"SQL_OBJECT_TYPE": "INDEX", "SQL_NAME": "QCUSTCDT_IX"}
    ]

    await tk.list_related("QIWS", "QCUSTCDT", "view")
    sql, binds = pool.calls[-1]
    assert " WHERE SQL_OBJECT_TYPE = ? ORDER BY" in sql
    assert binds == ["QIWS", "QCUSTCDT", "VIEW"]

    env = await tk.list_related("QIWS", "QCUSTCDT", "SYNONYM")
    assert env.error_code == _PREFLIGHT_INVALID_INPUT
    assert "VIEW" in env["error"]["message"]


async def test_describe_rejects_unknown_object_type(pool: _FakePool) -> None:
    env = await _toolkit().describe("QIWS.QCUSTCDT", "SYNONYM")
    assert env.error_code == _PREFLIGHT_INVALID_INPUT
    assert pool.calls == []
    await _toolkit().describe("QIWS.QCUSTCDT", "view")
    assert pool.calls[-1][1] == ["QCUSTCDT", "QIWS", "VIEW"]


async def test_describe_uses_wide_cap_and_reports_empty_ddl(pool: _FakePool) -> None:
    pool.rows = []
    env = await _toolkit().describe("QIWS.NOPE")
    assert pool.execute_kwargs["max_rows"] == mp_mod.DESCRIBE_MAX_ROWS + 1
    assert not env.ok
    assert env.error_code == "SQL_ERROR"
    assert "No DDL generated" in env["error"]["message"]
    assert env["error"]["details"]["object_name"] == "NOPE"


async def test_row_cap_comes_from_settings_and_truncation_is_explained(
    monkeypatch: pytest.MonkeyPatch, pool: _FakePool
) -> None:
    from config import settings

    monkeypatch.setattr(settings.tools, "ibmi_max_rows", 250)
    pool.rows = [{"A": i} for i in range(251)]
    pool.is_done = False
    env = await _toolkit().run_sql("SELECT * FROM QIWS.QCUSTCDT")
    assert pool.execute_kwargs == {
        "max_rows": 251,
        "page_size": 251,
        "timeout": 30.0,
        "max_result_bytes": MAX_RESULT_BYTES,
    }
    assert env["meta"]["rows"] == 250
    assert env["meta"]["truncated"] is True
    assert "FETCH FIRST" in env["meta"]["note"]


# ---------------------------------------------------------------------
# §G  ExploreBackend: one connection, no agent, read-only whatever the access
# ---------------------------------------------------------------------

EXPLORE_TARGET = replace(TARGET, pool_key=TARGET.pool_key + ":explore")


def _explorer(
    target: ConnectionTarget = EXPLORE_TARGET, **kwargs: Any
) -> tuple[IBMiToolkit, ExploreBackend]:
    backend = ExploreBackend(
        target, request_timeout=kwargs.pop("timeout", 30.0), **kwargs
    )
    return IBMiToolkit(backend=backend), backend


async def test_explore_never_resolves_a_profile_and_uses_its_own_pool(
    pool: _FakePool, resolver: _Resolver
) -> None:
    resolver.raises = AssertionError("exploration has no agent to resolve")
    toolkit, _ = _explorer()

    env = await toolkit.list_schemas()

    assert env.ok
    assert resolver.calls == []
    assert pool.pool_kwargs == {
        "server": TARGET.server,
        "jdbc_options": TARGET.jdbc_options,
        "key": EXPLORE_TARGET.pool_key,
        "lookup_as": "adam",
        "max_size": 2,
        "min_idle": 0,
        "acquire_timeout": 10.0,
    }


@pytest.mark.parametrize(
    ("options", "naming"),
    [
        ({"access": "read call", "naming": "system"}, "*SYS"),
        ({"access": "read call"}, "*SQL"),
    ],
)
async def test_explore_validates_with_the_connections_naming(
    pool: _FakePool, options: dict[str, str], naming: str
) -> None:
    toolkit, _ = _explorer(replace(EXPLORE_TARGET, jdbc_options=options))

    await toolkit.validate_sql("SELECT * FROM QIWS/QCUSTCDT")

    sql, binds = pool.calls[0]
    assert f"NAMING => '{naming}'" in sql
    assert binds == ["SELECT * FROM QIWS/QCUSTCDT"]


@pytest.mark.parametrize("access", ["read call", "all"])
async def test_explore_refuses_a_call_whatever_the_access(
    pool: _FakePool, access: str
) -> None:
    toolkit, _ = _explorer(replace(EXPLORE_TARGET, access=access))  # type: ignore[arg-type]

    for method in (toolkit.run_sql, toolkit.validate_and_run_sql):
        env = await method("CALL QSYS2.QCMDEXC('DSPLIBL')")
        assert env.error_code == PREFLIGHT_READ_ONLY_VIOLATION
        assert "Exploration is read-only" in env["error"]["message"]
    assert pool.calls == []


async def test_explore_refuses_what_is_not_an_exploration_operation(
    pool: _FakePool,
) -> None:
    toolkit, backend = _explorer()

    env = await toolkit.run_cl("DSPLIBL")
    assert env.error_code == PREFLIGHT_TOOL_NOT_IN_SCOPE
    env = await backend.dispatch(
        "release_hold", {}, label="run_write_tool", run_context=None, agent=AGENT
    )
    assert env.error_code == PREFLIGHT_TOOL_NOT_IN_SCOPE
    assert pool.calls == []


def _inline(statement: str) -> SimpleNamespace:
    tools = {
        "t": {
            "description": "x",
            "parameters": [{"name": "n", "type": "integer", "required": True}],
            "statement": statement,
        }
    }
    return SimpleNamespace(
        dependencies={"ibmi_tools": yaml.safe_dump({"tools": tools})}
    )


async def test_explore_runs_the_supplied_tool_with_its_parameters_bound(
    pool: _FakePool,
) -> None:
    toolkit, _ = _explorer()

    env = await toolkit.run_tool(
        "t", {"n": "5"}, agent=_inline("SELECT * FROM T WHERE N = :n")
    )

    assert env.ok
    assert pool.calls == [("SELECT * FROM T WHERE N = ?", [5])]


async def test_explore_refuses_a_tool_statement_that_acts_outside_the_query(
    pool: _FakePool,
) -> None:
    toolkit, _ = _explorer()

    env = await toolkit.run_tool(
        "t",
        {"n": 1},
        agent=_inline("SELECT QSYS2.QCMDEXC('DLTLIB X' || :n) FROM SYSIBM.SYSDUMMY1"),
    )

    assert env.error_code == PREFLIGHT_READ_ONLY_VIOLATION
    assert env["error"]["details"] == {"routine": "QCMDEXC"}
    assert pool.calls == []


async def test_explore_caps_rows_and_carries_the_deadline(pool: _FakePool) -> None:
    toolkit, _ = _explorer(max_rows=5, timeout=7.0)

    await toolkit.run_sql("SELECT * FROM QIWS.QCUSTCDT")

    assert pool.execute_kwargs == {
        "max_rows": 6,
        "page_size": 6,
        "timeout": 7.0,
        "max_result_bytes": MAX_RESULT_BYTES,
    }


@pytest.mark.parametrize(("fetched", "truncated"), [(3, False), (4, True)])
async def test_a_result_that_fills_the_limit_is_complete(
    pool: _FakePool, fetched: int, truncated: bool
) -> None:
    toolkit, _ = _explorer(max_rows=3)
    pool.rows = [{"A": i} for i in range(fetched)]
    pool.is_done = False  # what Mapepire answers for a full page

    env = await toolkit.run_sql("SELECT A FROM (VALUES 1, 2, 3) X(A)")

    assert env["data"] == [{"A": 0}, {"A": 1}, {"A": 2}]
    assert env["meta"].get("truncated", False) is truncated


async def test_explore_stamps_the_connection_it_explored_as(pool: _FakePool) -> None:
    toolkit, backend = _explorer()

    env = await toolkit.run_sql("SELECT 1 FROM SYSIBM.SYSDUMMY1")
    assert "via" not in env["meta"]  # the route stamps each envelope once
    backend.stamp(env)

    meta = env["meta"]
    assert (meta["ran_as"], meta["connection"], meta["via"]) == (
        "OHINSPECT@ACMEDEV",
        "ohinspect@acmedev",
        "explore",
    )


def test_a_stored_tool_yaml_nested_too_deeply_reads_as_no_tools(caplog) -> None:
    # dispatch never raises: the reader logs and finds no tools.
    caller = SimpleNamespace(
        dependencies={"ibmi_tools": "tools: " + "[" * 2000 + "]" * 2000}
    )
    assert mp_mod.find_yaml_tool("rows", caller) is None
    assert "ibmi: tool YAML agent.dependencies.ibmi_tools does not parse" in caplog.text
