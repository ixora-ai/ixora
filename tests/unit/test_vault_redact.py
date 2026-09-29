"""Values the vault handled are masked out of every log record.

Each test registers fresh random values: the record factory and the masked set
are process-wide, so fixed strings would leak masks into other tests.
"""

from __future__ import annotations

import io
import json
import logging
from collections.abc import Iterator
from uuid import uuid4

import pytest

from vault import redact


Log = tuple[logging.Logger, io.StringIO]


@pytest.fixture
def log() -> Iterator[Log]:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    logger = logging.getLogger(f"test.redact.{uuid4().hex}")
    logger.addHandler(handler)
    logger.propagate = False
    logger.setLevel(logging.INFO)
    yield logger, stream
    logger.removeHandler(handler)


def _secret() -> str:
    return f"pw-{uuid4().hex}"


def test_registered_value_is_masked_in_messages_and_args(log: Log) -> None:
    logger, stream = log
    secret = _secret()
    redact.register(secret)

    logger.info("password is %s", secret)
    logger.info(f"inline {secret} too")

    output = stream.getvalue()
    assert secret not in output
    assert output.count(redact.MASK) == 2


def test_tracebacks_are_masked(log: Log) -> None:
    logger, stream = log
    secret = _secret()
    redact.register(secret)

    try:
        raise RuntimeError(f"sign-on failed for {secret}")
    except RuntimeError:
        logger.exception("boom")

    output = stream.getvalue()
    assert "RuntimeError" in output
    assert secret not in output


def test_a_value_containing_another_is_masked_whole() -> None:
    short = _secret()
    long = f"{short}-and-more"
    redact.register(short)
    redact.register(long)

    assert redact.redact(f"x {long} y") == f"x {redact.MASK} y"


def test_short_values_are_not_masked() -> None:
    redact.register("abc")
    assert redact.redact("abc abc") == "abc abc"


def test_a_malformed_log_call_does_not_raise_from_the_factory(log: Log) -> None:
    logger, _ = log
    redact.register(_secret())
    logger.handlers[0].handleError = lambda record: None

    logger.info("two args %s %s", "only-one")  # formatting fails in the handler


# ---------------------------------------------------------------------------
# Password syntax
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "CHGUSRPRF USRPRF(JOE) PASSWORD(Secret123) STATUS(*ENABLED)",
            "CHGUSRPRF USRPRF(JOE) PASSWORD(********) STATUS(*ENABLED)",
        ),
        ("crtusrprf joe Secret123 text('x')", "crtusrprf joe ******** text('x')"),
        (
            "CRTUSRPRF USRPRF(JOE) PASSWORD('a b)c')",
            "CRTUSRPRF USRPRF(JOE) PASSWORD('********')",
        ),
        (
            "CHGPWD CURPWD(old1234) NEWPWD(new5678)",
            "CHGPWD CURPWD(********) NEWPWD(********)",
        ),
        ("CHGDSTPWD OLDPWD( abc123 )", "CHGDSTPWD OLDPWD( ******** )"),
        (
            "CALL QSYS2.QCMDEXC('CHGUSRPRF JOE PASSWORD(''s3cr3t'')')",
            "CALL QSYS2.QCMDEXC('CHGUSRPRF JOE PASSWORD('********')')",
        ),
        (
            "CALL QSYS2.QCMDEXC('CHGUSRPRF JOE s3cr3t')",
            "CALL QSYS2.QCMDEXC('CHGUSRPRF JOE ********')",
        ),
        (
            "SET ENCRYPTION PASSWORD = 'topsecret' WITH HINT 'h'",
            "SET ENCRYPTION PASSWORD = '********' WITH HINT 'h'",
        ),
        ("set encryption password 'topsecret'", "set encryption password '********'"),
        (
            "SELECT ENCRYPT_AES(NAME, 'keypass1', 'hint') FROM T",
            "SELECT ENCRYPT_AES(NAME, '********', '********') FROM T",
        ),
        (
            "SELECT DECRYPT_CHAR(COL, 'keypass1') FROM T",
            "SELECT DECRYPT_CHAR(COL, '********') FROM T",
        ),
        (
            "CALL QSYS2.CHANGE_USER_PROFILE(P_USER_NAME => 'JOE', P_PASSWORD => 'abc12345')",
            "CALL QSYS2.CHANGE_USER_PROFILE(P_USER_NAME => 'JOE', P_PASSWORD => '********')",
        ),
    ],
)
def test_password_parameters_are_masked(text: str, expected: str) -> None:
    assert redact.redact(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "CHGUSRPRF JOE PASSWORD(*NONE)",
        "CHGUSRPRF JOE *SAME",
        "CHGUSRPRF USRPRF(&USR) PASSWORD(&PW)",
        "SET ENCRYPTION PASSWORD = :HV",
        "SELECT SYSTEM_VALUE_NAME FROM QSYS2.SYSTEM_VALUE_INFO WHERE NAME = 'QPWDEXPITV'",
        "DSPUSRPRF USRPRF(JOE)",
    ],
)
def test_special_values_and_variables_are_kept(text: str) -> None:
    assert redact.redact(text) == text


def test_a_value_inside_a_json_string_is_masked() -> None:
    secret = f'pw"{uuid4().hex}\\x'
    redact.register(secret)
    encoded = json.dumps({"command": f"sign on with {secret}"})

    assert secret not in redact.redact(encoded)
    assert json.dumps(secret)[1:-1] not in redact.redact(encoded)


def test_redact_value_walks_json_and_keeps_keys() -> None:
    secret = _secret()
    redact.register(secret)
    value = {
        "tools": [{"tool_args": {"command": "CHGUSRPRF JOE PASSWORD(abc12345)"}}],
        secret: (secret, 3, None),
    }

    assert redact.redact_value(value) == {
        "tools": [{"tool_args": {"command": "CHGUSRPRF JOE PASSWORD(********)"}}],
        secret: (redact.MASK, 3, None),
    }


def test_forget_drops_only_what_the_owner_alone_registered() -> None:
    mine, shared = _secret(), _secret()
    owner, other = uuid4(), uuid4()
    redact.register(mine, owner=owner)
    redact.register(shared, owner=owner)
    redact.register(shared, owner=other)

    redact.forget(owner)

    assert redact.redact(mine) == mine
    assert redact.redact(shared) == redact.MASK


def test_password_syntax_is_masked_in_log_lines(log: Log) -> None:
    logger, stream = log
    redact.install()

    logger.info("running %s", "CHGUSRPRF JOE PASSWORD(Hunter22)")

    assert "Hunter22" not in stream.getvalue()
    assert "PASSWORD(********)" in stream.getvalue()
