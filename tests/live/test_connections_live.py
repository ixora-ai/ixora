"""Live checks of a stored connection's IBM i side against a real daemon.

Pins what the fakes in ``tests/unit`` and ``tests/integration`` assume: the
certificate probe reads the daemon's real certificate, a job opens only through
a matching pin, and the one sign-on statement runs as the connection's user
under every read-only JDBC access level on a real release. The database side
of the service is covered by ``tests/integration/test_connections_service.py``.
"""

from __future__ import annotations

import asyncio
import re
from uuid import uuid4

import pytest

from connections.service import ConnectionsService, ConnectionTarget
from connections.signon import SPECIAL_AUTHORITIES, sign_on
from mapepire import (
    DaemonServer,
    MapepireCertificateError,
    certificate_fingerprint,
    close_pool,
    fetch_certificate,
    resolve,
)

pytestmark = pytest.mark.requires_ibmi


def _pinned(server: DaemonServer, pin: str) -> DaemonServer:
    return server.model_copy(update={"fingerprint": pin})


@pytest.fixture(scope="module")
def pin(live_server: DaemonServer) -> str:
    async def read() -> bytes:
        addresses = await resolve(live_server.host, live_server.port, "")
        der, _ = await fetch_certificate(
            live_server.host, live_server.port, addresses=addresses
        )
        return der

    return certificate_fingerprint(asyncio.run(read()))


async def test_probe_reads_the_daemon_certificate(
    live_server: DaemonServer, pin: str
) -> None:
    info = await ConnectionsService().probe_certificate(
        live_server.host, live_server.port, person="live"
    )

    assert info.fingerprint == pin
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", pin)
    assert info.subject and info.issuer


@pytest.mark.parametrize("access", ["read only", "read call"])
async def test_sign_on_through_the_pin_reads_the_profile(
    live_server: DaemonServer, pin: str, access: str
) -> None:
    address = (await resolve(live_server.host, live_server.port, "live"))[0]
    info = await sign_on(_pinned(live_server, pin), {"access": access}, address)

    assert info.user == live_server.user.upper()
    assert info.system_name
    assert info.release and re.fullmatch(r"\d+\.\d+", info.release)
    assert set(info.special_authorities) <= set(SPECIAL_AUTHORITIES)


async def test_a_wrong_pin_is_refused_before_signing_on(
    live_server: DaemonServer, pin: str
) -> None:
    wrong = "sha256:" + "0" * 64

    with pytest.raises(MapepireCertificateError) as info:
        address = (await resolve(live_server.host, live_server.port, "live"))[0]
        await sign_on(_pinned(live_server, wrong), {"access": "read only"}, address)

    assert (info.value.expected, info.value.actual) == (wrong, pin)


async def test_query_runs_on_the_pinned_pool(
    live_server: DaemonServer, pin: str
) -> None:
    target = ConnectionTarget(
        connection_id=uuid4(),
        name="live",
        user=live_server.user.upper(),
        system_name=None,
        server=_pinned(live_server, pin),
        jdbc_options={"access": "read only"},
        access="read only",
        pool_key="conn:live-test:v1",
        owner="test",
    )
    try:
        rows = await ConnectionsService().query(
            target,
            "SELECT CURRENT USER AS USER_NAME FROM SYSIBM.SYSDUMMY1 WHERE 1 = ?",
            [1],
        )
    finally:
        await close_pool(target.pool_key)

    assert rows == [{"USER_NAME": live_server.user.upper()}]
