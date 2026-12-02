"""Reading the sign-on row (system, release, group, effective special
authorities), and how the synchronous service runs the sign-on coroutine."""

from __future__ import annotations

import asyncio
from typing import Any

import anyio
import pytest

import connections.service as service_mod
import connections.signon as signon
from connections.signon import SIGN_ON_SQL, SPECIAL_AUTHORITIES, parse_sign_on
from mapepire import DaemonServer, QueryResult

ROW: dict[str, Any] = {
    "SYSTEM_NAME": "ACMEDEV ",
    "USER_NAME": "OHINSPECT",
    "RELEASE": "7.5",
    "GROUP_PROFILE": "*NONE",
    "ALLOBJ": 0,
    "SECADM": 0,
    "JOBCTL": 1,
    "SPLCTL": 0,
    "SAVSYS": 0,
    "SERVICE": 0,
    "AUDIT": 1,
    "IOSYSCFG": 0,
}


def test_parse_reads_held_authorities_in_canonical_order() -> None:
    info = parse_sign_on(ROW)

    assert info.system_name == "ACMEDEV"
    assert info.user == "OHINSPECT"
    assert info.release == "7.5"
    assert info.special_authorities == ["*JOBCTL", "*AUDIT"]
    assert info.group_profile is None


def test_parse_keeps_a_group_and_tolerates_what_is_not_visible() -> None:
    info = parse_sign_on(
        ROW | {"GROUP_PROFILE": "ORDGRP    ", "RELEASE": None, "JOBCTL": None}
    )

    assert info.group_profile == "ORDGRP"
    assert info.release is None
    assert info.special_authorities == ["*AUDIT"]


def test_one_statement_checks_every_special_authority() -> None:
    for authority in SPECIAL_AUTHORITIES:
        assert f"SQL_CHECK_SPECIAL_AUTHORITY('{authority}') AS {authority[1:]}" in (
            SIGN_ON_SQL
        )


def test_system_name_is_the_network_attribute_not_the_rdb_name() -> None:
    # CURRENT SERVER is the *LOCAL RDB name (IHOST on a system named COMMON1).
    assert "SYSTEM_STATUS_INFO_BASIC S) AS SYSTEM_NAME" in SIGN_ON_SQL
    assert "CURRENT SERVER" not in SIGN_ON_SQL


class _FakeConnection:
    opened: list[tuple[DaemonServer, dict[str, str] | None]] = []

    def __init__(
        self,
        server: DaemonServer,
        *,
        jdbc_options: dict[str, str] | None = None,
        addresses: list[str] | None = None,
        lookup_as: str | None,
    ) -> None:
        self.opened.append((server, jdbc_options))

    async def connect(self) -> _FakeConnection:
        return self

    async def close(self) -> None:
        return None

    async def query_all(
        self, sql: str, *, max_rows: int, max_result_bytes: int
    ) -> QueryResult:
        assert sql == SIGN_ON_SQL
        return QueryResult(id="1", success=True, data=[ROW], is_done=True)


async def test_sign_on_opens_one_job_with_the_connection_options(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(signon, "MapepireConnection", _FakeConnection)
    server = DaemonServer(
        host="acmedev",
        user="OHINSPECT",
        password="pw",
        fingerprint="sha256:" + "a" * 64,
    )

    info = await signon.sign_on(server, {"access": "read only"}, "192.0.2.10")

    assert info.system_name == "ACMEDEV"
    assert _FakeConnection.opened == [(server, {"access": "read only"})]


async def test_a_request_worker_thread_runs_coroutines_on_the_app_loop() -> None:
    """Mapepire pools belong to the app's loop; closing one must happen there."""
    app_loop = asyncio.get_running_loop()

    async def running_loop() -> asyncio.AbstractEventLoop:
        return asyncio.get_running_loop()

    assert await anyio.to_thread.run_sync(service_mod._run, running_loop) is app_loop


def test_without_an_app_loop_coroutines_get_their_own() -> None:
    async def answer() -> int:
        return 42

    assert service_mod._run(answer) == 42
