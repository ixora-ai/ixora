"""Values the vault handled are masked out of every log record.

Each test registers fresh random values: the record factory and the masked set
are process-wide, so fixed strings would leak masks into other tests.
"""

from __future__ import annotations

import io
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
