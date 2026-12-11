"""``app.factory.configure_logging``: ixora's own INFO lines reach a handler.

uvicorn configures only its own loggers and the root logger has no handler, so
without this the ``ibmi.explore`` audit line, the ``ibmi.invoke`` line, and the
Mapepire pool lines were dropped in the running API.
"""

from __future__ import annotations

import io
from types import SimpleNamespace
import logging

import pytest

from app import factory


@pytest.fixture
def stream(monkeypatch: pytest.MonkeyPatch) -> io.StringIO:
    buffer = io.StringIO()
    monkeypatch.setattr(factory._IXORA_HANDLER, "stream", buffer)
    return buffer


@pytest.mark.parametrize(
    "name",
    [
        "connections.explore",
        "agents.tools.ibmi.toolkit",
        "mapepire.pool",
        "app._approval_mode",
        "runtime.approvals",
        "toolbox.supervisor",
        "sources.service",
    ],
)
def test_ixora_info_lines_are_printed_once_with_their_fields(
    stream: io.StringIO, name: str
) -> None:
    factory.configure_logging("INFO")
    factory.configure_logging("INFO")  # a second call adds no second handler

    logging.getLogger(name).info(
        "ibmi.explore", extra={"ref": "adam@acmedev", "ok": False}
    )

    assert stream.getvalue() == (
        f"INFO {name}: ibmi.explore ref='adam@acmedev' ok=False\n"
    )


def test_extra_fields_are_masked(stream: io.StringIO) -> None:
    factory.configure_logging("INFO")

    logging.getLogger("connections.explore").info(
        "ibmi.explore", extra={"sql": "SET ENCRYPTION PASSWORD = 'Hunter22'"}
    )

    assert "Hunter22" not in stream.getvalue()
    assert "PASSWORD = '********'" in stream.getvalue()


def test_the_agno_logger_is_masked(monkeypatch: pytest.MonkeyPatch) -> None:
    from agno.utils.log import logger as agno_logger

    buffer = io.StringIO()
    handler = logging.StreamHandler(buffer)
    monkeypatch.setattr(agno_logger, "handlers", [handler])
    factory.configure_logging("DEBUG")

    agno_logger.debug("Running: run_cl(command=CHGUSRPRF JOE PASSWORD(Hunter22))")

    assert "Hunter22" not in buffer.getvalue()
    assert "PASSWORD(********)" in buffer.getvalue()


def test_websockets_debug_lines_stay_off_at_debug() -> None:
    factory.configure_logging("DEBUG")
    try:
        assert not logging.getLogger("websockets.client").isEnabledFor(logging.DEBUG)
    finally:
        factory.configure_logging("INFO")


def test_uncaught_thread_exceptions_are_logged_and_masked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import threading

    buffer = io.StringIO()
    handler = logging.StreamHandler(buffer)
    monkeypatch.setattr(factory._UNCAUGHT, "handlers", [handler])
    factory.configure_logging("INFO")

    def boom() -> None:
        raise RuntimeError("CHGUSRPRF JOE PASSWORD(Hunter22) failed")

    thread = threading.Thread(target=boom, name="worker")
    thread.start()
    thread.join()

    assert "uncaught exception in thread worker" in buffer.getvalue()
    assert "RuntimeError" in buffer.getvalue()
    assert "Hunter22" not in buffer.getvalue()


def test_a_tool_call_prints_its_audit_line(stream: io.StringIO) -> None:
    from runtime.audit import record_call

    factory.configure_logging("INFO")
    record_call(
        source="shop",
        connection="shop-ro",
        connection_id=None,
        ran_as="devuser",
        via="agent",
        caller="devuser",
        agent=SimpleNamespace(id="postgres-sales", team_id="shop-team"),
    )
    record_call("explore", "shop-ro", None, "devuser", "explore", "devuser")

    assert stream.getvalue() == (
        "INFO runtime.audit: tool.call source=shop connection=shop-ro "
        "connection_id= ran_as=devuser via=agent caller=devuser "
        "agent=postgres-sales team=shop-team\n"
        "INFO runtime.audit: tool.call source=explore connection=shop-ro "
        "connection_id= ran_as=devuser via=explore caller=devuser agent= team=\n"
    )
