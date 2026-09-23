"""``require_read_only_sql`` — the lexical half of the read-only floor."""

from __future__ import annotations

import pytest

from agents.tools.ibmi.envelope import (
    PREFLIGHT_INVALID_INPUT,
    PREFLIGHT_READ_ONLY_VIOLATION,
)
from agents.tools.ibmi.preflight import MAX_SQL_LENGTH, require_read_only_sql


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT 1 FROM SYSIBM.SYSDUMMY1",
        "select * from qiws.qcustcdt;",
        "  \n WITH t AS (SELECT 1 AS n FROM SYSIBM.SYSDUMMY1) SELECT n FROM t",
        "VALUES 1",
        "-- leading comment\nSELECT 1 FROM SYSIBM.SYSDUMMY1",
        "/* block\ncomment */ SELECT 1 FROM SYSIBM.SYSDUMMY1",
        "(SELECT 1 FROM SYSIBM.SYSDUMMY1)",
        "SELECT(1) FROM SYSIBM.SYSDUMMY1",
        "SELECT 'a;b' FROM SYSIBM.SYSDUMMY1",
        "SELECT 'a;b' FROM SYSIBM.SYSDUMMY1;",
        'SELECT "odd;name" FROM SYSIBM.SYSDUMMY1',
        "SELECT * FROM T WHERE NAME = 'O''Brien'",
        "SELECT 'FINAL TABLE (INSERT INTO T VALUES (1))' FROM SYSIBM.SYSDUMMY1",
        "SELECT NEW_TABLE, OLD_TABLE FROM T -- FINAL TABLE (INSERT ...)",
        "SELECT * FROM FINAL_TABLE(1)",
        "SELECT QSYS2.QCMDEXC('DSPLIBL') FROM SYSIBM.SYSDUMMY1",
    ],
)
def test_queries_pass(statement: str) -> None:
    assert require_read_only_sql(statement) is None


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM QIWS.QCUSTCDT",
        "delete from qiws.qcustcdt where 1=1",
        "UPDATE QIWS.QCUSTCDT SET BALDUE = 0",
        "INSERT INTO QIWS.QCUSTCDT VALUES (1)",
        "CALL QSYS2.QCMDEXC('CLRPFM QIWS/QCUSTCDT')",
        "SET SCHEMA QIWS",
        "MERGE INTO T USING S ON 1=1 WHEN MATCHED THEN DELETE",
        "CREATE TABLE QTEMP.X (A INT)",
        "/* SELECT */ DROP TABLE QTEMP.X",
        "-- SELECT\nTRUNCATE QIWS.QCUSTCDT",
        "SELECT 1 FROM SYSIBM.SYSDUMMY1; DELETE FROM QIWS.QCUSTCDT",
        "SELECT ';x' FROM SYSIBM.SYSDUMMY1; DELETE FROM QIWS.QCUSTCDT",
        "SELECT 'a;b', 'c' FROM SYSIBM.SYSDUMMY1; DELETE FROM QIWS.QCUSTCDT",
        # Data-change table references are queries to the JDBC driver, so the
        # access=read call floor lets the INSERT inside run (verified live).
        "SELECT * FROM FINAL TABLE (INSERT INTO QIWS.QCUSTCDT (CUSNUM) VALUES (1))",
        "SELECT * FROM NEW TABLE (INSERT INTO QIWS.QCUSTCDT (CUSNUM) VALUES (1))",
        "select cusnum from old table (delete from qiws.qcustcdt where cusnum = 1)",
        "WITH x AS (SELECT 1 FROM SYSIBM.SYSDUMMY1) SELECT * FROM FINAL\n TABLE(INSERT INTO T VALUES (1))",
        "SELECT * FROM /* c */ FINAL TABLE (INSERT INTO T VALUES ('x'))",
        "",
        "   ",
    ],
)
def test_non_queries_and_multi_statements_are_rejected(statement: str) -> None:
    err = require_read_only_sql(statement)
    assert err is not None
    assert err.code == PREFLIGHT_READ_ONLY_VIOLATION


def test_oversize_statement_is_invalid_input() -> None:
    err = require_read_only_sql("SELECT " + "1," * MAX_SQL_LENGTH)
    assert err is not None
    assert err.code == PREFLIGHT_INVALID_INPUT
    assert err.details == {"length": 7 + 2 * MAX_SQL_LENGTH, "max": MAX_SQL_LENGTH}


def test_unterminated_comment_is_rejected() -> None:
    err = require_read_only_sql("/* never closed SELECT 1")
    assert err is not None
    assert err.code == PREFLIGHT_READ_ONLY_VIOLATION


@pytest.mark.parametrize(
    "statement",
    [
        "CALL ORDLIB.RELEASE_HOLD(1, 'ok')",
        "  call qsys2.qcmdexc('DSPLIBL')",
        "-- release\nCALL ORDLIB.RELEASE_HOLD(?)",
    ],
)
def test_read_call_connections_may_call(statement: str) -> None:
    assert require_read_only_sql(statement, allow_call=True) is None
    err = require_read_only_sql(statement)
    assert err is not None and err.code == PREFLIGHT_READ_ONLY_VIOLATION


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM QIWS.QCUSTCDT",
        "CALL A(1); DELETE FROM QIWS.QCUSTCDT",
        "SELECT * FROM FINAL TABLE (INSERT INTO T VALUES (1))",
    ],
)
def test_read_call_still_refuses_other_writes(statement: str) -> None:
    err = require_read_only_sql(statement, allow_call=True)
    assert err is not None
    assert err.code == PREFLIGHT_READ_ONLY_VIOLATION


def test_the_refusal_names_what_the_connection_allows() -> None:
    err = require_read_only_sql("UPDATE T SET A = 1", allow_call=True)
    assert err is not None
    assert "SELECT / WITH / VALUES / CALL" in err.message
    assert err.details == {"first_token": "UPDATE"}
