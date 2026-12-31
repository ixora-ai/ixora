"""``require_read_only_sql`` — the lexical half of the read-only floor — and
``require_explore_sql``, the read-only rule of ``ixora explore``."""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from agents.tools.ibmi.envelope import (
    PREFLIGHT_INVALID_INPUT,
    PREFLIGHT_READ_ONLY_VIOLATION,
)
from agents.tools.ibmi.preflight import (
    MAX_SQL_LENGTH,
    require_explore_sql,
    require_read_only_sql,
)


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


@pytest.mark.parametrize(
    ("statement", "first"),
    [
        ("SELECT1: BEGIN DELETE FROM T END", "SELECT1"),
        ("select1: begin delete from t end", "SELECT1"),
        ("WITH$L: BEGIN DELETE FROM T END", "WITH$L"),
        ("VALUES#2: BEGIN DELETE FROM T END", "VALUES#2"),
        ("(SELECT@X: BEGIN DELETE FROM T END)", "SELECT@X"),
        ("SELECTÉ: BEGIN DELETE FROM T END", "SELECTÉ"),
        ("CALL1: BEGIN DELETE FROM T END", "CALL1"),
    ],
)
@pytest.mark.parametrize("allow_call", [False, True])
def test_the_first_keyword_is_a_whole_word(
    statement: str, first: str, allow_call: bool
) -> None:
    """A label (or any word) that only starts with an allowed keyword is not
    that keyword: Db2 reads ``SELECT1:`` as a label, not as SELECT."""
    err = require_read_only_sql(statement, allow_call=allow_call)
    assert err is not None
    assert err.code == PREFLIGHT_READ_ONLY_VIOLATION
    assert err.details == {"first_token": first}


# A comment marker inside a literal or a delimited identifier, and a quote mark
# inside a comment, used to hide what followed them from the gate.
_HIDDEN_WRITES = [
    "SELECT '--', C FROM FINAL TABLE (INSERT INTO MYLIB.T (C) VALUES 1)",
    'SELECT "--" FROM FINAL TABLE (INSERT INTO MYLIB.T (C) VALUES 1)',
    "SELECT 1 FROM T -- don't\n; DELETE FROM X",
]


@pytest.mark.parametrize("statement", _HIDDEN_WRITES)
@pytest.mark.parametrize("allow_call", [False, True])
def test_quotes_and_comments_no_longer_hide_a_write(
    statement: str, allow_call: bool
) -> None:
    err = require_read_only_sql(statement, allow_call=allow_call)
    assert err is not None
    assert err.code == PREFLIGHT_READ_ONLY_VIOLATION


@pytest.mark.parametrize(
    "statement",
    ["SELECT 1 FROM SYSIBM.SYSDUMMY1 -- it's fine", 'SELECT "a;b--c" FROM T'],
)
def test_quotes_in_comments_and_markers_in_identifiers_still_pass(
    statement: str,
) -> None:
    assert require_read_only_sql(statement) is None


# Db2 for i nests bracketed comments (verified on IBM i 7.4): a keyword or a
# quote mark inside the nested comment is comment text, so it must neither pass
# for the first keyword nor open a literal that hides what follows it.
_NESTED_COMMENT_WRITES = [
    "/* /* */ SELECT */ DELETE FROM MYLIB.T",
    "SELECT * FROM /* /* */ ' */ FINAL TABLE (INSERT INTO MYLIB.T (C) VALUES 1) --'",
    "/* /* */ SELECT 1 FROM SYSIBM.SYSDUMMY1",  # never closed: all comment
]


@pytest.mark.parametrize("statement", _NESTED_COMMENT_WRITES)
@pytest.mark.parametrize("allow_call", [False, True])
def test_nested_comments_hide_no_write(statement: str, allow_call: bool) -> None:
    err = require_read_only_sql(statement, allow_call=allow_call)
    assert err is not None
    assert err.code == PREFLIGHT_READ_ONLY_VIOLATION


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT 1 AS A /* /* */ , 2 AS B */ FROM SYSIBM.SYSDUMMY1",
        "SELECT 1 AS A /* /* */ ' */ , 2 AS B --'\nFROM SYSIBM.SYSDUMMY1",
        "/* /* a */ b */ SELECT 1 FROM SYSIBM.SYSDUMMY1",
    ],
)
def test_queries_with_nested_comments_pass(statement: str) -> None:
    assert require_read_only_sql(statement) is None
    assert require_explore_sql(statement) is None


def test_a_call_behind_a_nested_comment_is_not_a_query() -> None:
    err = require_explore_sql("/* /* */ SELECT ' */ CALL QSYS2.QCMDEXC('DLTLIB X') --'")
    assert err is not None
    assert err.details == {"first_token": "CALL"}


# ---------------------------------------------------------------------------
# require_explore_sql
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("statement", "routine"),
    [
        ("SELECT QSYS2.QCMDEXC('DSPLIBL') FROM SYSIBM.SYSDUMMY1", "QCMDEXC"),
        ("VALUES QSYS2.QCMDEXC('X')", "QCMDEXC"),
        ("SELECT QSYS2.\"QCMDEXC\"('X') FROM SYSIBM.SYSDUMMY1", "QCMDEXC"),
        ('SELECT "QSYS2"/"QCMDEXC" (\'X\') FROM SYSIBM.SYSDUMMY1', "QCMDEXC"),
        ("select qcmdexc ('x') from sysibm.sysdummy1", "QCMDEXC"),
        (
            "SELECT * FROM TABLE(QSYS2.HTTP_GET_VERBOSE('http://h', '')) X",
            "HTTP_GET_VERBOSE",
        ),
        ("VALUES SYSTOOLS.HTTPGETCLOB('http://h', '')", "HTTPGETCLOB"),
        (
            "VALUES SYSTOOLS.GENERATE_SPREADSHEET('/tmp/x', 'LIB/F')",
            "GENERATE_SPREADSHEET",
        ),
        (
            "VALUES SYSTOOLS.GENERATE_PDF('123456/QUSER/QZDASOINIT', 'QPJOBLOG', 1, "
            "'/tmp/x.pdf')",
            "GENERATE_PDF",
        ),
        (
            "SELECT * FROM TABLE(QSYS2.RECEIVE_DATA_QUEUE(DATA_QUEUE => 'Q', "
            "DATA_QUEUE_LIBRARY => 'L')) X",
            "RECEIVE_DATA_QUEUE",
        ),
        ("VALUES MQSEND('hello')", "MQSEND"),
        ("VALUES MQRECEIVE()", "MQRECEIVE"),
        ("SELECT * FROM TABLE(MQRECEIVEALL()) T", "MQRECEIVEALL"),
        ("SELECT '--', QCMDEXC('X') FROM SYSIBM.SYSDUMMY1", "QCMDEXC"),
        ("SELECT 1 FROM SYSIBM.SYSDUMMY1 /* a */ WHERE QCMDEXC('X') = 1", "QCMDEXC"),
        (
            "SELECT 1 FROM SYSIBM.SYSDUMMY1 /* /* */ ' */ WHERE QSYS2.QCMDEXC('X') = 1 --'",
            "QCMDEXC",
        ),
        (
            "VALUES SYSTOOLS.SEND_EMAIL(TO_EMAIL => 'x@y', SUBJECT => 's', BODY => 'b')",
            "SEND_EMAIL",
        ),
        (
            "SELECT * FROM TABLE(SYSTOOLS.CHANGE_USER_PROFILE(P_USER_NAME => 'BOB', "
            "P_STATUS => '*DISABLED', PREVIEW => 'NO')) X",
            "CHANGE_USER_PROFILE",
        ),
        (
            "SELECT * FROM TABLE(QSYS2.REMOVE_USER_INDEX_ENTRY(USER_INDEX => 'IX', "
            "USER_INDEX_LIBRARY => 'L', OPERATION => 'LT', REMOVE_VALUE => '1')) X",
            "REMOVE_USER_INDEX_ENTRY",
        ),
        (
            "VALUES SYSTOOLS.ADD_VALIDATION_LIST_ENTRY(VALIDATION_LIST_LIBRARY => 'L', "
            "VALIDATION_LIST_NAME => 'V', VALIDATION_USER => 'U', PASSWORD => 'P')",
            "ADD_VALIDATION_LIST_ENTRY",
        ),
        (
            "VALUES SYSTOOLS.CHANGE_VALIDATION_LIST_ENTRY('L', 'V', 'U', 'P')",
            "CHANGE_VALIDATION_LIST_ENTRY",
        ),
        (
            "VALUES SYSTOOLS.REMOVE_VALIDATION_LIST_ENTRY('L', 'V', 'U')",
            "REMOVE_VALIDATION_LIST_ENTRY",
        ),
        ("VALUES SYSTOOLS.IFS_UNLINK(PATH_NAME => '/tmp/x')", "IFS_UNLINK"),
        ("VALUES SYSTOOLS.IFS_RENAME('/tmp/a', '/tmp/b')", "IFS_RENAME"),
        (
            "VALUES SYSTOOLS.REPLY_INQUIRY_MESSAGES(MESSAGE_ID => 'CPA7025', "
            "RESPONSE => 'I')",
            "REPLY_INQUIRY_MESSAGES",
        ),
        ("VALUES NEXT VALUE FOR MYLIB.SEQ", "NEXT VALUE FOR"),
        ("SELECT NEXT  VALUE\nFOR MYLIB.SEQ FROM SYSIBM.SYSDUMMY1", "NEXT VALUE FOR"),
        ("SELECT U&\"\\0051CMDEXC\"('X') FROM SYSIBM.SYSDUMMY1", 'U&"…"'),
    ],
)
def test_explore_refuses_routines_that_act_outside_the_query(
    statement: str, routine: str
) -> None:
    err = require_explore_sql(statement)
    assert err is not None
    assert err.code == PREFLIGHT_READ_ONLY_VIOLATION
    assert err.details == {"routine": routine}


@pytest.mark.parametrize("statement", ["CALL QSYS2.QCMDEXC('X')", "DELETE FROM T"])
def test_explore_names_its_own_rule_for_a_non_query(statement: str) -> None:
    err = require_explore_sql(statement)
    assert err is not None
    assert err.code == PREFLIGHT_READ_ONLY_VIOLATION
    assert "Exploration is read-only" in err.message
    assert "access is 'all'" not in err.message


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT * FROM FINAL TABLE (INSERT INTO T VALUES 1)",
        *_HIDDEN_WRITES[:2],
        "SELECT 1 FROM SYSIBM.SYSDUMMY1; DROP TABLE T",
    ],
)
def test_explore_passes_the_read_only_gates_refusal_through(statement: str) -> None:
    assert require_explore_sql(statement) == require_read_only_sql(statement)
    assert require_explore_sql(statement) is not None


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT 'QCMDEXC(' FROM SYSIBM.SYSDUMMY1",
        "SELECT 1 FROM SYSIBM.SYSDUMMY1 -- QCMDEXC(",
        "SELECT HTTP_CODE FROM MYLIB.LOG",
        "SELECT QCMDEXC_COUNT FROM MYLIB.T",
        "SELECT * FROM MYLIB.MYQCMDEXC",
        "SELECT MQSEND_COUNT, NEXT_VALUE FROM MYLIB.T",
        "SELECT SEND_EMAIL_COUNT, IFS_UNLINKED FROM MYLIB.T",
        "SELECT * FROM TABLE(QSYS2.USER_INDEX_ENTRIES(USER_INDEX => 'IX', "
        "USER_INDEX_LIBRARY => 'L')) X",
        "VALUES PREVIOUS VALUE FOR MYLIB.SEQ",
        'SELECT "odd--name" FROM T',
        "VALUES U&'\\0041'",
    ],
)
def test_explore_allows_names_that_only_look_alike(statement: str) -> None:
    assert require_explore_sql(statement) is None


# Whitespace and comments, with the quotes and markers that could end one early.
_GAP = st.lists(
    st.sampled_from(
        [
            " ",
            "\n",
            "\t",
            "/* x */",
            "/* ' */",
            '/* " ; */',
            "/* /* n */ ' */",
            "-- it's\n",
            "--\n",
        ]
    ),
    min_size=1,
    max_size=4,
).map(" ".join)
# Values and names that hold a comment marker, a semicolon or an escaped quote.
_COLUMN = st.sampled_from(
    ["'a'", "'it''s'", "'--'", "'/*'", "';'", "'\"'", "1", "X'00'"]
    + ['"C"', '"a--b"', '"/*"', '"a;b"', '"a""b"']
)


@settings(max_examples=500, deadline=None)
@given(
    columns=st.lists(st.tuples(_GAP, _COLUMN), min_size=1, max_size=5),
    gap=_GAP,
    write=st.sampled_from(["DELETE FROM T", "DROP TABLE T", "CALL P()"]),
)
def test_no_mix_of_comments_and_quotes_hides_a_write_or_breaks_a_query(
    columns: list[tuple[str, str]], gap: str, write: str
) -> None:
    query = "SELECT" + ",".join(g + column for g, column in columns) + gap + " FROM T"
    assert require_read_only_sql(query) is None
    assert require_explore_sql(query) is None

    for hidden in (
        f"{query}{gap};{gap}{write}",
        f"{gap}{write}{gap}{query}",
        f"{query}{gap}, FINAL{gap}TABLE{gap}(INSERT INTO T VALUES 1)",
    ):
        assert require_read_only_sql(hidden) is not None
    http = f"{query}{gap}, TABLE(QSYS2.{gap}HTTP_GET{gap}('x'))"
    assert require_explore_sql(http) is not None
