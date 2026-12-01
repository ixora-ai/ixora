"""Live checks of the in-process Mapepire client against a real daemon.

Only ``QSYS2`` catalog views and ``SYSIBM.SYSDUMMY1`` are touched, so the
tests run on any IBM i. Beyond proving the happy path, this file pins the
protocol facts the fake daemon in ``tests/unit`` cannot: whether the daemon
answers ``ping``/``exit`` (neither official client sends them), how a bad
password surfaces, and that a timed-out statement leaves the pool healthy.
"""

from __future__ import annotations

import pytest

from mapepire import (
    DaemonServer,
    MapepireAuthError,
    MapepireConnection,
    MapepireConnectionError,
    MapepirePool,
    MapepireQueryError,
    MapepireTimeoutError,
)

# Verified 2026-09-21 against Mapepire on IBM i 7.5: the daemon answers
# ``ping`` (alive/db_alive) and ``exit``, so both stay in the client.
pytestmark = pytest.mark.requires_ibmi


async def test_connect_and_values(live_server: DaemonServer) -> None:
    async with MapepireConnection(live_server, lookup_as="test") as conn:
        assert conn.job
        result = await conn.query_all("VALUES 1")
    assert result.is_done
    assert len(result.data) == 1
    assert list(result.data[0].values()) == [1]


async def test_daemon_answers_ping(live_server: DaemonServer) -> None:
    """Decides whether the pool's idle probe can stay a protocol ``ping``."""
    async with MapepireConnection(live_server, lookup_as="test") as conn:
        try:
            pong = await conn.ping()
        except MapepireQueryError as exc:  # pragma: no cover - documents the daemon
            pytest.fail(f"daemon rejected ping: {exc}")
        assert pong.success


async def test_pagination_caps_rows_and_closes_cursor(
    live_server: DaemonServer,
) -> None:
    async with MapepireConnection(live_server, lookup_as="test") as conn:
        result = await conn.query_all(
            "SELECT COLUMN_NAME FROM QSYS2.SYSCOLUMNS FETCH FIRST 2500 ROWS ONLY",
            page_size=1000,
            max_rows=1500,
        )
        assert len(result.data) == 1500
        assert result.is_done is False
        # The job is still usable after sqlclose.
        assert (await conn.query_all("VALUES 2")).data


async def test_bad_password_is_an_auth_error(live_server: DaemonServer) -> None:
    """The daemon accepts the socket and rejects ``connect`` (no HTTP 401)."""
    bad = DaemonServer(
        host=live_server.host,
        port=live_server.port,
        user=live_server.user,
        password="definitely-wrong",
        ignore_unauthorized=True,
    )
    with pytest.raises(MapepireAuthError) as info:
        await MapepireConnection(bad, lookup_as="test").connect()
    assert isinstance(info.value, MapepireConnectionError)
    assert "rejected the credentials" in str(info.value)


async def test_timeout_discards_the_job_and_pool_recovers(
    live_server: DaemonServer,
) -> None:
    pool = MapepirePool(live_server, max_size=1, request_timeout=1.0, lookup_as="test")
    with pytest.raises(MapepireTimeoutError):
        await pool.execute(
            "SELECT QSYS2.QCMDEXC('DLYJOB DLY(3)') FROM SYSIBM.SYSDUMMY1"
        )
    assert pool.size == 0
    assert (await pool.execute("VALUES 3")).data
    await pool.close()


async def test_sql_error_keeps_the_job(live_server: DaemonServer) -> None:
    pool = MapepirePool(live_server, max_size=1, lookup_as="test")
    with pytest.raises(MapepireQueryError) as info:
        await pool.execute("SELECT * FROM QSYS2.NO_SUCH_VIEW_XYZ")
    assert info.value.sql_state
    assert pool.size == 1
    assert (await pool.execute("VALUES 4")).data
    await pool.close()


async def test_parse_statement_types_select_vs_delete(
    live_server: DaemonServer,
) -> None:
    """Pins the SQL_STATEMENT_TYPE values the read-only gate relies on."""
    parse = (
        "SELECT DISTINCT SQL_STATEMENT_TYPE FROM TABLE(QSYS2.PARSE_STATEMENT("
        "SQL_STATEMENT => ?, NAMING => '*SQL', DECIMAL_POINT => '*PERIOD', "
        "SQL_STRING_DELIMITER => '*APOSTSQL')) AS P"
    )
    pool = MapepirePool(live_server, max_size=1, lookup_as="test")
    select = await pool.execute(parse, ["SELECT * FROM QIWS.QCUSTCDT"])
    delete = await pool.execute(parse, ["DELETE FROM QIWS.QCUSTCDT"])
    await pool.close()
    assert [r["SQL_STATEMENT_TYPE"] for r in select.data] == ["QUERY"]
    assert [r["SQL_STATEMENT_TYPE"] for r in delete.data] != ["QUERY"]


# Nothing creates this table: under ``access=read call`` JT400 refuses the
# statement before Db2 resolves the object (SQLSTATE 42505), and under
# ``access=all`` the same statement reaches Db2 and fails as "not found"
# (SQL0204, SQLSTATE 42704) — so the two access modes are told apart without
# ever writing a row.
_WRITE_PROBE = "INSERT INTO QTEMP.IXORA_RO_PROBE VALUES (1)"


async def test_read_call_job_refuses_writes(live_server: DaemonServer) -> None:
    """``access=read call`` is enforced by the driver, not just our gate."""
    pool = MapepirePool(
        live_server, max_size=1, jdbc_options={"access": "read call"}, lookup_as="test"
    )
    with pytest.raises(MapepireQueryError) as info:
        await pool.execute(_WRITE_PROBE)
    assert info.value.sql_state == "42505", str(info.value)
    # CALL still works under read call (needed by describe / run_cl).
    assert (
        await pool.execute("SELECT QSYS2.QCMDEXC('DSPLIBL') FROM SYSIBM.SYSDUMMY1")
    ).data
    await pool.close()


async def test_read_call_job_does_not_see_a_data_change_table_reference(
    live_server: DaemonServer,
) -> None:
    """Pins why ``require_read_only_sql`` rejects ``FINAL/NEW/OLD TABLE (...)``.

    JT400 classifies ``SELECT ... FROM FINAL TABLE (INSERT ...)`` as a query, so
    ``access=read call`` lets the INSERT inside run. QTEMP is private to this
    job and vanishes with it, so nothing persists.
    """
    pool = MapepirePool(
        live_server, max_size=1, jdbc_options={"access": "read call"}, lookup_as="test"
    )
    # CALL is allowed under read call, which is how a QTEMP file can exist here.
    await pool.execute("CALL QSYS2.QCMDEXC('CRTPF FILE(QTEMP/IXORARO) RCDLEN(10)')")
    with pytest.raises(MapepireQueryError) as plain:
        await pool.execute("INSERT INTO QTEMP.IXORARO VALUES ('plain')")
    assert plain.value.sql_state == "42505"
    hidden = await pool.execute(
        "SELECT * FROM FINAL TABLE (INSERT INTO QTEMP.IXORARO VALUES ('final'))"
    )
    assert len(hidden.data) == 1  # the driver let the write through
    count = await pool.execute("SELECT COUNT(*) AS N FROM QTEMP.IXORARO")
    await pool.close()
    assert list(count.data[0].values()) == [1]


async def test_access_all_job_lets_the_same_write_reach_db2(
    live_server: DaemonServer,
) -> None:
    """Proves the test above is not vacuous: without the floor Db2 sees the INSERT."""
    pool = MapepirePool(
        live_server, max_size=1, jdbc_options={"access": "all"}, lookup_as="test"
    )
    with pytest.raises(MapepireQueryError) as info:
        await pool.execute(_WRITE_PROBE)
    await pool.close()
    assert info.value.sql_state == "42704", str(info.value)  # object not found


async def test_expanded_array_binds_reach_the_driver(live_server: DaemonServer) -> None:
    """The driver accepts ``IN (?, ?)`` with one bind per item — the shape
    ``bind_named_parameters`` produces for a YAML array parameter."""
    pool = MapepirePool(live_server, max_size=1, lookup_as="test")
    result = await pool.execute(
        "SELECT SCHEMA_NAME FROM QSYS2.SYSSCHEMAS WHERE SCHEMA_NAME IN (?, ?) "
        "ORDER BY SCHEMA_NAME",
        ["QSYS2", "QIWS"],
    )
    await pool.close()
    assert sorted(r["SCHEMA_NAME"] for r in result.data) == ["QIWS", "QSYS2"]


async def test_catalog_builtins_related_objects_and_generate_sql(
    live_server: DaemonServer,
) -> None:
    """The two builtins that are not plain SELECTs work under ``read call``."""
    pool = MapepirePool(
        live_server, max_size=1, jdbc_options={"access": "read call"}, lookup_as="test"
    )
    related = await pool.execute(
        "SELECT * FROM TABLE(SYSTOOLS.RELATED_OBJECTS(LIBRARY_NAME => ?, "
        "FILE_NAME => ?)) ORDER BY SQL_OBJECT_TYPE, SQL_NAME",
        ["QIWS", "QCUSTCDT"],
    )
    assert related.is_done  # QIWS.QCUSTCDT has no dependents on a stock system
    ddl = await pool.execute(
        "CALL QSYS2.GENERATE_SQL(DATABASE_OBJECT_NAME => ?, "
        "DATABASE_OBJECT_LIBRARY_NAME => ?, DATABASE_OBJECT_TYPE => ?, "
        "CREATE_OR_REPLACE_OPTION => '1', PRIVILEGES_OPTION => '0', "
        "STATEMENT_FORMATTING_OPTION => '0', SOURCE_STREAM_FILE_END_OF_LINE => 'LF', "
        "SOURCE_STREAM_FILE_CCSID => 1208)",
        ["QCUSTCDT", "QIWS", "TABLE"],
        max_rows=20_000,
    )
    await pool.close()
    text = "\n".join(str(r.get("SRCDTA") or "") for r in ddl.data)
    assert "CREATE" in text.upper() and "QCUSTCDT" in text.upper()
