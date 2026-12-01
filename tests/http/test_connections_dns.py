"""F22 at the connections sites: a host a member chooses is looked up with a
bound, and add, check and update sign on where they read the certificate.

A probe, an add (check and update take the same path) and a stored
connection's pool each look up a host its owner chose. A lookup has no timeout
of its own: the request's timeout ends the wait, not the lookup, so on the
event loop's resolver one member's DNS that never answers keeps a thread of
the loop's default executor per request. Each test gives the loop 5 threads
and makes 5 attempts on names that never resolve; the loop must still run
other work at once afterwards.
"""

from __future__ import annotations

import asyncio
import functools
import socket
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

import mapepire.pool as pool_mod
from auth.principals import Principal
from mapepire import DaemonServer, MapepireConnection, MapepireError, MapepirePool
from tests.fakes.mapepire_daemon import FakeMapepire
from tests.fixtures.dns import silent_dns
from tests.http.test_connections_router import ADAM, _body, network  # noqa: F401

SILENT = [f"h{n}.attacker.example" for n in range(5)]
PIN = "sha256:" + "ab" * 32


async def _executor_is_free() -> bool:
    """The loop's default executor runs a call within a second."""
    try:
        return await asyncio.wait_for(asyncio.to_thread(lambda: True), 1.0)
    except TimeoutError:
        return False


@pytest.mark.parametrize("route", ["/connections/probe", "/connections"])
async def test_one_members_silent_dns_holds_no_shared_thread(
    network: Callable[[Principal], httpx.AsyncClient],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    route: str,
) -> None:
    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=5))
    with silent_dns(monkeypatch, *SILENT):
        async with network(ADAM) as mallory:
            for host in SILENT:  # one at a time: each answers at its deadline
                body = _body(8076, host=host)
                if route.endswith("probe"):
                    body = {"host": host, "port": 8076}
                answer = await mallory.post(route, json=body)
                assert answer.status_code == 400
        assert await _executor_is_free()


async def test_probes_of_one_silent_name_at_once_hold_no_shared_thread(
    network: Callable[[Principal], httpx.AsyncClient],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """20 at once: they share one lookup for half a second, then are refused
    at once; each waits on a thread of its own for that long at most."""
    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=5))
    with silent_dns(monkeypatch, SILENT[0]):
        async with network(ADAM) as mallory:
            started = time.monotonic()
            answers = await asyncio.gather(
                *(
                    mallory.post(
                        "/connections/probe", json={"host": SILENT[0], "port": 8076}
                    )
                    for _ in range(20)
                )
            )
            elapsed = time.monotonic() - started
        assert [a.status_code for a in answers] == [400] * 20
        assert elapsed < 3.0
        assert await _executor_is_free()


async def test_a_stored_connections_pool_holds_no_shared_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Explore and agent tool calls open jobs through a pool on the stored
    host, which its owner may point at a name whose DNS never answers."""
    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=5))
    monkeypatch.setattr(
        pool_mod,
        "MapepireConnection",
        functools.partial(MapepireConnection, open_timeout=0.3),
    )
    with silent_dns(monkeypatch, *SILENT):
        for host in SILENT:
            pool = MapepirePool(
                DaemonServer(
                    host=host, user="MALLORY", password=SecretStr("pw"), fingerprint=PIN
                ),
                max_size=1,
                lookup_as="test",
            )
            with pytest.raises(MapepireError):
                async with pool.connection():
                    pass
            await pool.close()
        assert await _executor_is_free()


async def test_add_signs_on_where_it_read_the_certificate(
    network: Callable[[Principal], httpx.AsyncClient],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A name that answers the daemon's address for the certificate read, and
    another address for the sign-on, must not move the sign-on: the host is
    looked up once, and the sign-on goes where the pinned certificate was."""
    looked_up: list[str] = []
    real = socket.getaddrinfo

    def getaddrinfo(host: Any, port: Any, *args: Any, **kwargs: Any) -> Any:
        if host != "ibmi.example":
            return real(host, port, *args, **kwargs)
        looked_up.append(host)
        if len(looked_up) == 1:  # the daemon
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]
        # Then an address where nothing listens on that port.
        return [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", port, 0, 0))]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    async with (
        FakeMapepire(tls=True, reject_connect=True) as daemon,
        network(ADAM) as adam,
    ):
        assert daemon.pin is not None
        answer = await adam.post(
            "/connections", json=_body(daemon.port, daemon.pin, host="ibmi.example")
        )

    assert daemon.requests["connect"] == 1  # the sign-on reached the daemon
    assert looked_up == ["ibmi.example"]
    assert answer.status_code == 400
    assert "rejected the sign-on" in answer.json()["detail"]
