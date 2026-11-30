"""``app.factory.ixora_base_app``: ixora's routes travel with each AgentOS app.

When an AgentOS app is mounted under a path prefix (``/full``), the CLI
drives it through one base URL, so ``/full/connections`` must resolve next to
``/full/agents`` rather than only at the parent's root.
"""

from __future__ import annotations

from collections.abc import Callable

import anyio
import pytest
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from starlette.types import Message

from app.factory import ixora_base_app


@pytest.fixture
def mounted() -> TestClient:
    parent = FastAPI()
    parent.mount("/full", ixora_base_app())
    return TestClient(parent)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/full/auth/me"),
        ("GET", "/full/connections"),
        ("POST", "/full/manifests:apply"),
        ("GET", "/full/agents/order-holds/runtime"),
        ("GET", "/full/agents:runtime"),
        ("PUT", "/full/agents/order-holds/bindings"),
        ("GET", "/full/secrets"),
    ],
)
def test_ixora_routes_resolve_under_the_mount(
    mounted: TestClient, method: str, path: str
) -> None:
    """No principal here, so a route that exists refuses with 401, not 404."""
    response = mounted.request(method, path, json={})
    assert response.status_code == 401
    assert response.json()["error_id"] == "authentication_required"


def test_the_parent_root_serves_none_of_them(mounted: TestClient) -> None:
    assert mounted.get("/connections").status_code == 404


@pytest.fixture
def served() -> TestClient:
    """ixora's base app, as main builds it, with a listing and a run stream of
    its own."""
    app = ixora_base_app()

    @app.get("/listing")
    def listing(n: int) -> list[dict[str, str]]:
        return [{"id": f"agent-{i}", "description": "x" * 40} for i in range(n)]

    @app.get("/stream")
    def stream() -> StreamingResponse:
        events = (f"event: RunContent\ndata: {i}\n\n" for i in range(200))
        return StreamingResponse(events, media_type="text/event-stream")

    return TestClient(app)


def test_large_responses_are_gzipped(served: TestClient) -> None:
    big = served.get("/listing", params={"n": 100})
    assert big.headers["content-encoding"] == "gzip"
    assert len(big.json()) == 100  # httpx decodes it
    assert int(big.headers["content-length"]) < len(big.content) / 4

    small = served.get("/listing", params={"n": 1})
    assert "content-encoding" not in small.headers


async def test_run_streams_are_not_compressed(served: TestClient) -> None:
    """Each event reaches the client as the route yields it: a gzipped event
    stream would be held back until a compressed block fills."""
    sent: list[Message] = []
    done = anyio.Event()
    requested = False

    async def receive() -> Message:
        nonlocal requested
        if not requested:
            requested = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await done.wait()
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        sent.append(message)
        if message["type"] == "http.response.body" and not message.get("more_body"):
            done.set()

    scope = {
        "type": "http",
        "method": "GET",
        "path": "/stream",
        "raw_path": b"/stream",
        "query_string": b"",
        "root_path": "",
        "scheme": "http",
        "server": ("test", 80),
        "headers": [(b"accept-encoding", b"gzip")],
    }
    await served.app(scope, receive, send)  # type: ignore[arg-type]

    start, *bodies = sent
    assert b"content-encoding" not in dict(start["headers"])
    chunks = [m["body"] for m in bodies if m["body"]]
    assert len(chunks) == 200
    assert chunks[0] == b"event: RunContent\ndata: 0\n\n"


def test_the_api_docs_carry_the_product_name_and_version(
    build: Callable[..., FastAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("IXORA_VERSION", "1.2.3")

    info = build().openapi()["info"]

    assert (info["title"], info["version"]) == ("Ixora", "1.2.3")
