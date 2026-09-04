"""Unit coverage for ``scripts/wait_for_db.py`` — the entrypoint's ``WAIT_FOR_DB`` step.

libpq's ``PQping`` is patched out, so no server is contacted. The tests pin the
two properties ``scripts/entrypoint.sh`` relies on: the loop keeps probing until
the server answers ``OK``, and a server that never answers ends in a non-zero
exit instead of a false "Database ready.".
"""

from __future__ import annotations

import time
from collections.abc import Callable

import pytest
from psycopg import pq

from scripts import wait_for_db as mod


@pytest.fixture
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Record ``time.sleep`` calls instead of sleeping."""
    slept: list[float] = []
    monkeypatch.setattr(time, "sleep", slept.append)
    return slept


def test_waits_until_ping_ok(
    monkeypatch: pytest.MonkeyPatch, no_sleep: list[float]
) -> None:
    statuses = [pq.Ping.NO_RESPONSE, pq.Ping.REJECT, pq.Ping.OK]
    probed: list[bytes] = []

    def fake_ping(conninfo: bytes) -> pq.Ping:
        probed.append(conninfo)
        return statuses[len(probed) - 1]

    monkeypatch.setattr(mod, "_ping", fake_ping)

    assert mod.wait_for_db("db-host", "5433", timeout=60) is True
    assert len(probed) == 3
    assert b"host=db-host port=5433" in probed[0]
    assert no_sleep == [mod.INTERVAL, mod.INTERVAL]


def test_gives_up_after_timeout(
    monkeypatch: pytest.MonkeyPatch,
    frozen_clock: Callable[[float], None],
) -> None:
    pings = 0

    def fake_ping(conninfo: bytes) -> pq.Ping:
        nonlocal pings
        pings += 1
        return pq.Ping.NO_RESPONSE

    monkeypatch.setattr(mod, "_ping", fake_ping)
    monkeypatch.setattr(time, "sleep", frozen_clock)

    assert mod.wait_for_db("db-host", "5432", timeout=2 * mod.INTERVAL) is False
    assert pings == 3  # t=0, t=1, t=2 — the probe at the deadline is the last


def test_main_exit_codes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DB_HOST", "agentos-db")
    monkeypatch.setenv("DB_PORT", "5432")
    seen: list[tuple[str, str]] = []

    def fake_wait(host: str, port: str, timeout: float = mod.TIMEOUT) -> bool:
        seen.append((host, port))
        return host == "agentos-db"

    monkeypatch.setattr(mod, "wait_for_db", fake_wait)

    assert mod.main() == 0
    assert seen == [("agentos-db", "5432")]

    monkeypatch.setenv("DB_HOST", "unreachable")
    assert mod.main() == 1
    assert "unreachable:5432" in capsys.readouterr().err
