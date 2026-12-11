"""``app.loopback``: the plain-HTTP listener on 127.0.0.1 for the scheduler."""

from __future__ import annotations

import asyncio
import signal
import socket
from types import FrameType

import httpx
import pytest
from fastapi import FastAPI

from app.loopback import loopback_listener


def _app() -> FastAPI:
    app = FastAPI()

    @app.get("/health")
    def _health() -> dict[str, str]:
        return {"status": "ok"}

    return app


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def _get(port: int) -> int:
    async with httpx.AsyncClient() as client:
        response = await client.get(f"http://127.0.0.1:{port}/health")
    return response.status_code


def test_nothing_listens_without_a_port() -> None:
    async def scenario() -> None:
        async with loopback_listener(_app()) as server:
            assert server is None

    asyncio.run(scenario())


def test_serves_the_app_until_the_context_ends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    port = _free_port()
    monkeypatch.setenv("IXORA_LOOPBACK_PORT", str(port))

    async def scenario() -> None:
        async with loopback_listener(_app()) as server:
            assert server is not None
            assert await _get(port) == 200
        with pytest.raises(httpx.ConnectError):
            await _get(port)

    asyncio.run(scenario())


def test_sigterm_stops_the_listener_and_reaches_the_main_server(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The main uvicorn server's handler still gets SIGTERM, so both stop."""
    port = _free_port()
    monkeypatch.setenv("IXORA_LOOPBACK_PORT", str(port))
    received: list[int] = []

    def main_server(sig: int, frame: FrameType | None) -> None:
        received.append(sig)

    async def scenario() -> None:
        async with loopback_listener(_app()) as server:
            assert server is not None
            signal.raise_signal(signal.SIGTERM)
            while not received:
                await asyncio.sleep(0.01)
            assert server.should_exit

    from sse_starlette.sse import AppStatus

    previous = signal.signal(signal.SIGTERM, main_server)
    try:
        asyncio.run(scenario())
        assert signal.getsignal(signal.SIGTERM) is main_server
    finally:
        signal.signal(signal.SIGTERM, previous)
        # The stop set sse-starlette's process-wide exit flag, which would end
        # every later SSE response (the MCP SDK's) in this test process.
        AppStatus.should_exit = False
    assert received == [signal.SIGTERM]
