"""``app.factory.configure_logging``: ixora's own INFO lines reach a handler.

uvicorn configures only its own loggers and the root logger has no handler, so
without this the ``ibmi.explore`` audit line, the ``ibmi.invoke`` line, and the
Mapepire pool lines were dropped in the running API.
"""

from __future__ import annotations

import io
import logging

import pytest

from app import factory


@pytest.fixture
def stream(monkeypatch: pytest.MonkeyPatch) -> io.StringIO:
    buffer = io.StringIO()
    monkeypatch.setattr(factory._IXORA_HANDLER, "stream", buffer)
    return buffer


@pytest.mark.parametrize(
    "name", ["connections.explore", "agents.tools.ibmi.toolkit", "mapepire.pool"]
)
def test_ixora_info_lines_are_printed_once_with_their_fields(
    stream: io.StringIO, name: str
) -> None:
    factory.configure_logging("INFO")
    factory.configure_logging("INFO")  # a second call adds no second handler

    logging.getLogger(name).info(
        "ibmi.explore", extra={"ref": "adam@common1", "ok": False}
    )

    assert stream.getvalue() == (
        f"INFO {name}: ibmi.explore ref='adam@common1' ok=False\n"
    )
