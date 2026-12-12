"""F22 at the connections sites: a host a member chooses is looked up with a
bound, and add, check and update sign on where they read the certificate.

A probe, an add (check and update take the same path) and a stored
connection's pool each look up a host its owner chose. A lookup has no timeout
of its own: the request's timeout ends the wait, not the lookup, so on the
event loop's resolver one member's DNS that never answers keeps a thread of
the loop's default executor per request. Each test gives the loop 5 threads
and makes 5 attempts on names that never resolve; none of the loop's threads
may be the one that waits for the resolver.
"""

from __future__ import annotations

import asyncio
import functools
import socket
import threading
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
EXECUTOR = "loop-default"


def _small_default_executor() -> None:
    """The loop's default executor: 5 threads, named so a test can tell them."""
    asyncio.get_running_loop().set_default_executor(
        ThreadPoolExecutor(max_workers=5, thread_name_prefix=EXECUTOR)
    )


def _watch_resolver(
    monkeypatch: pytest.MonkeyPatch, hold: threading.Event | None = None
) -> list[str]:
    """The names of the threads that call the resolver :func:`silent_dns`
    installed for a name of :data:`SILENT`, in order. With ``hold``, such a
    call waits until it is set instead of silent_dns's 10 s, so the name stays
    silent however slow the runner is."""
    callers: list[str] = []
    silent = socket.getaddrinfo

    def getaddrinfo(host: Any, port: Any, *args: Any, **kwargs: Any) -> Any:
        if host not in SILENT:
            return silent(host, port, *args, **kwargs)
        callers.append(threading.current_thread().name)
        if hold is None:
            return silent(host, port, *args, **kwargs)
        hold.wait()
        raise socket.gaierror(socket.EAI_AGAIN, "Temporary failure in name resolution")

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    return callers


def _loop_threads(callers: list[str]) -> list[str]:
    """The threads of the loop's default executor among ``callers``."""
    return [name for name in callers if name.startswith(EXECUTOR)]


@pytest.mark.parametrize("route", ["/connections/probe", "/connections"])
async def test_one_members_silent_dns_holds_no_shared_thread(
    network: Callable[[Principal], httpx.AsyncClient],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    route: str,
) -> None:
    _small_default_executor()
    with silent_dns(monkeypatch, *SILENT):
        callers = _watch_resolver(monkeypatch)
        async with network(ADAM) as mallory:
            for host in SILENT:  # one at a time: each answers at its deadline
                body = _body(8076, host=host)
                if route.endswith("probe"):
                    body = {"host": host, "port": 8076}
                answer = await mallory.post(route, json=body)
                assert answer.status_code == 400
        assert callers  # the first name was looked up
        assert _loop_threads(callers) == []


async def test_probes_of_one_silent_name_at_once_hold_no_shared_thread(
    network: Callable[[Principal], httpx.AsyncClient],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """20 at once: they share one lookup for half a second, then are refused
    at once; each waits on a thread of its own for that long at most, never
    for the DNS. The name stays silent until every probe has its answer, so
    an answer that waited for the DNS would never come."""
    _small_default_executor()
    hold = threading.Event()
    with silent_dns(monkeypatch, SILENT[0]):
        callers = _watch_resolver(monkeypatch, hold)
        try:
            async with network(ADAM) as mallory:
                answers = await asyncio.wait_for(  # a deadline only for a hang
                    asyncio.gather(
                        *(
                            mallory.post(
                                "/connections/probe",
                                json={"host": SILENT[0], "port": 8076},
                            )
                            for _ in range(20)
                        )
                    ),
                    60,
                )
        finally:
            hold.set()
        assert [a.status_code for a in answers] == [400] * 20
        assert callers == ["host-lookup"]  # one lookup, on its own thread


async def test_a_stored_connections_pool_holds_no_shared_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Explore and agent tool calls open jobs through a pool on the stored
    host, which its owner may point at a name whose DNS never answers."""
    _small_default_executor()
    monkeypatch.setattr(
        pool_mod,
        "MapepireConnection",
        functools.partial(MapepireConnection, open_timeout=0.3),
    )
    with silent_dns(monkeypatch, *SILENT):
        callers = _watch_resolver(monkeypatch)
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
        assert callers  # the first name was looked up
        assert _loop_threads(callers) == []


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
