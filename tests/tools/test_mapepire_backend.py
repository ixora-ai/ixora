"""Tests for the Mapepire execution backend (agents/tools/ibmi/backends/mapepire.py).

No socket is opened: ``get_pool`` is monkeypatched with a recorder that
captures the ``(sql, binds)`` the backend produced and replays a canned
``QueryResult`` (or raises). The toolkit prologue is exercised through
``IBMiToolkit()`` so gate → backend → Envelope is covered.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

import agents.tools.ibmi.backends.mapepire as mp_mod
from agents.tools.ibmi import (
    PREFLIGHT_INVALID_INPUT,
    RUNTIME_TOOL_NOT_FOUND,
    IBMiToolkit,
)
from agents.tools.ibmi.backends import MapepireBackend
from agents.tools.ibmi.backends.mapepire import (
    bind_named_parameters,
    build_builtin_call,
)
from agents.tools.ibmi.envelope import (
    PREFLIGHT_INVALID_INPUT as _PREFLIGHT_INVALID_INPUT,
    PREFLIGHT_READ_ONLY_VIOLATION,
    RUNTIME_MAPEPIRE_AUTH_FAILED,
    RUNTIME_MAPEPIRE_TIMEOUT,
    RUNTIME_MAPEPIRE_UNREACHABLE,
)
from mapepire import (
    MapepireAuthError,
    MapepireConnectionError,
    MapepireQueryError,
    MapepireTimeoutError,
    QueryResult,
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


@pytest.fixture
def pool(monkeypatch: pytest.MonkeyPatch) -> _FakePool:
    fake = _FakePool()

    def _get_pool(server: Any, **kw: Any) -> _FakePool:
        fake.pool_kwargs = kw
        return fake

    monkeypatch.setattr(mp_mod, "get_pool", _get_pool)
    monkeypatch.setenv("DB2i_HOST", "ibmi.example")
    monkeypatch.setenv("DB2i_USER", "u")
    monkeypatch.setenv("DB2i_PASS", "p")
    return fake


def _toolkit(**kwargs: Any) -> IBMiToolkit:
    return IBMiToolkit(**kwargs)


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
    assert binds == ["QI%", 0, mp_mod.CATALOG_LIMIT]
    assert env.ok


async def test_list_tables_and_columns(pool: _FakePool) -> None:
    tk = _toolkit()
    await tk.list_tables("QIWS")
    assert pool.calls[-1][1] == ["QIWS", "*ALL", "*ALL", 0, mp_mod.CATALOG_LIMIT]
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
    assert binds == ["SELECT * FROM QIWS.QCUSTCDT"]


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
        "    source: default\n"
        "    description: x\n"
        "    parameters:\n"
        "      - name: n\n"
        "        type: integer\n"
        "        required: true\n"
        "    statement: SELECT * FROM T WHERE N = :n\n"
    )
    ctx = SimpleNamespace(dependencies={"ibmi_tools": inline})
    env = await MapepireBackend().dispatch(
        "my_tool", {"n": "5"}, label="run_tool", run_context=ctx
    )
    assert env.ok
    assert pool.calls == [("SELECT * FROM T WHERE N = ?", [5])]

    env = await MapepireBackend().dispatch(
        "my_tool", {}, label="run_tool", run_context=ctx
    )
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
    ctx = SimpleNamespace(dependencies={"ibmi_tools": inline})
    env = await MapepireBackend().dispatch(
        "my_tool", {}, label="run_tool", run_context=ctx
    )
    assert env.error_code == RUNTIME_TOOL_NOT_FOUND
    assert pool.calls == []


async def test_request_timeout_rides_on_each_call(pool: _FakePool) -> None:
    """A pool created earlier (boot warm-up) still honours this toolkit's deadline."""
    env = await _toolkit(request_timeout=7).run_sql("SELECT 1 FROM SYSIBM.SYSDUMMY1")
    assert env.ok
    assert pool.execute_kwargs["timeout"] == 7.0
    assert "request_timeout" not in pool.pool_kwargs


async def test_run_tool_unknown_yaml_tool(pool: _FakePool) -> None:
    env = await MapepireBackend().dispatch(
        "nope", {}, label="run_tool", run_context=None
    )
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
    ctx = SimpleNamespace(dependencies={"ibmi_tools": inline})
    env = await MapepireBackend().dispatch(
        "off_tool", {}, label="run_tool", run_context=ctx
    )
    assert env.error_code == RUNTIME_TOOL_NOT_FOUND
    assert pool.calls == []


# ---------------------------------------------------------------------
# §D  error mapping
# ---------------------------------------------------------------------


async def test_missing_credentials_is_unreachable(
    monkeypatch: pytest.MonkeyPatch, pool: _FakePool
) -> None:
    monkeypatch.delenv("DB2i_HOST")
    env = await _toolkit().run_sql("SELECT 1 FROM SYSIBM.SYSDUMMY1")
    assert env.error_code == RUNTIME_MAPEPIRE_UNREACHABLE
    assert pool.calls == []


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
    if code == "SQL_ERROR":
        assert env["error"]["details"] == {"sql_rc": -204, "sql_state": "42704"}
    if code == RUNTIME_MAPEPIRE_AUTH_FAILED:
        assert "user and password" in env["error"]["message"]


def test_resolve_server_reads_the_compose_port_name(
    monkeypatch: pytest.MonkeyPatch, pool: _FakePool
) -> None:
    monkeypatch.setenv("DB2_PORT", "18076")
    server = mp_mod.resolve_server()
    assert server is not None and server.port == 18076


async def test_output_parms_surface_in_meta(pool: _FakePool) -> None:
    pool.output_parms = [{"index": 1, "name": "OUT1", "value": "x"}]
    env = await _toolkit().run_sql("SELECT 1 FROM SYSIBM.SYSDUMMY1")
    assert env["meta"]["output_parms"] == pool.output_parms


# ---------------------------------------------------------------------
# §E  read-only floor
# ---------------------------------------------------------------------


async def test_pool_opens_with_the_read_only_jdbc_floor(pool: _FakePool) -> None:
    await _toolkit().run_sql("SELECT 1 FROM SYSIBM.SYSDUMMY1")
    assert pool.pool_kwargs["jdbc_options"] == {"access": "read call"}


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
        "    source: default\n"
        "    description: x\n"
        "    parameters:\n"
        "      - name: n\n"
        "        type: integer\n"
        "    statement: UPDATE T SET A = 0 WHERE N = :n\n"
    )
    ctx = SimpleNamespace(dependencies={"ibmi_tools": inline})
    env = await MapepireBackend().dispatch(
        "zap", {"n": 1}, label="run_tool", run_context=ctx
    )
    assert env.error_code == PREFLIGHT_READ_ONLY_VIOLATION
    assert pool.calls == []


async def test_jdbc_options_without_access_keep_the_read_only_floor(
    monkeypatch: pytest.MonkeyPatch, pool: _FakePool
) -> None:
    """Adding an unrelated option must not silently open the job for writes."""
    from config import settings

    monkeypatch.setattr(settings.tools, "db2i_jdbc_options", "naming=sql")
    assert settings.tools.ibmi_read_only
    env = await _toolkit().run_sql("DELETE FROM QIWS.QCUSTCDT")
    assert env.error_code == PREFLIGHT_READ_ONLY_VIOLATION
    env = await _toolkit().run_sql("SELECT 1 FROM SYSIBM.SYSDUMMY1")
    assert env.ok
    assert pool.pool_kwargs["jdbc_options"] == {"naming": "sql", "access": "read call"}


async def test_access_all_opens_the_job_and_drops_the_gates(
    monkeypatch: pytest.MonkeyPatch, pool: _FakePool
) -> None:
    from config import settings

    monkeypatch.setattr(settings.tools, "db2i_jdbc_options", "access=all")
    env = await _toolkit().run_sql("DELETE FROM QIWS.QCUSTCDT")
    assert env.ok
    assert pool.calls == [("DELETE FROM QIWS.QCUSTCDT", None)]
    assert pool.pool_kwargs["jdbc_options"] == {"access": "all"}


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
    assert pool.execute_kwargs["max_rows"] == mp_mod.DESCRIBE_MAX_ROWS
    assert not env.ok
    assert env.error_code == "SQL_ERROR"
    assert "No DDL generated" in env["error"]["message"]
    assert env["error"]["details"]["object_name"] == "NOPE"


async def test_row_cap_comes_from_settings_and_truncation_is_explained(
    monkeypatch: pytest.MonkeyPatch, pool: _FakePool
) -> None:
    from config import settings

    monkeypatch.setattr(settings.tools, "ibmi_max_rows", 250)
    pool.is_done = False
    env = await _toolkit().run_sql("SELECT * FROM QIWS.QCUSTCDT")
    assert pool.execute_kwargs == {"max_rows": 250, "page_size": 250, "timeout": 30.0}
    assert env["meta"]["truncated"] is True
    assert "FETCH FIRST" in env["meta"]["note"]
