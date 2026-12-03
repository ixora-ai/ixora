"""A toolkit held to public addresses connects only to an address it checked.

The URL check (:func:`toolkits.ssrf.check_url`) resolves the host and checks
every address, but the MCP client then resolved the host again to connect. A
host whose DNS answers a public address to the check and a private one to the
connect (DNS rebinding) got past the check. agno builds every connection of an
``MCPTools`` (the handshake, and each per-run session a header provider opens)
with ``agno.tools.mcp.mcp._build_fastmcp_client``. This patch wraps it: when
:class:`toolkits.runtime.IxoraMCPTools` marks the connection parameters with
:data:`PIN` (a toolkit without private reach), the client's HTTP connection
pool resolves the host itself at each TCP connect, refuses it unless every
address is public (:func:`toolkits.ssrf.public_addresses`), and connects to
one of those addresses. TLS still names the host, so SNI, the certificate
check and the ``Host`` header are unchanged. A proxy from the environment
(``HTTPS_PROXY``) still carries the call; the proxy then resolves the host.

The boot fails if agno's builder, or the httpx2 client's transport and pool,
move.
"""

from __future__ import annotations

from typing import Any

import anyio.to_thread
import httpcore2
import httpx2

# The connection-parameter key that carries whose lookups the pinned connect
# counts against (the toolkit's owner).
PIN = "_ixora_pin_person"


class _PublicOnly(httpcore2.AsyncNetworkBackend):
    """Connects a host only to an address it resolved and found public."""

    def __init__(self, backend: httpcore2.AsyncNetworkBackend, person: str) -> None:
        self._backend = backend
        self._person = person

    async def connect_tcp(
        self, host: str, port: int, *args: Any, **kwargs: Any
    ) -> httpcore2.AsyncNetworkStream:
        from toolkits.ssrf import UrlRefused, public_addresses

        try:
            addresses = await anyio.to_thread.run_sync(
                public_addresses, host, port, self._person
            )
        except UrlRefused as exc:
            raise httpcore2.ConnectError(str(exc)) from None
        error: Exception | None = None
        for address in addresses:
            try:
                return await self._backend.connect_tcp(address, port, *args, **kwargs)
            except (httpcore2.ConnectError, httpcore2.ConnectTimeout) as exc:
                error = exc
        assert error is not None
        raise error

    async def connect_unix_socket(
        self, *args: Any, **kwargs: Any
    ) -> httpcore2.AsyncNetworkStream:
        raise httpcore2.ConnectError("a toolkit connects over TCP only")

    async def sleep(self, seconds: float) -> None:
        await self._backend.sleep(seconds)


def _pool(client: httpx2.AsyncClient) -> httpcore2.AsyncConnectionPool:
    """The client's direct connection pool, or a loud failure if it moved."""
    pool = getattr(getattr(client, "_transport", None), "_pool", None)
    if not isinstance(pool, httpcore2.AsyncConnectionPool) or not isinstance(
        getattr(pool, "_network_backend", None), httpcore2.AsyncNetworkBackend
    ):
        raise RuntimeError(
            "httpx2's AsyncClient no longer keeps its connection pool at "
            "_transport._pool._network_backend: update app._pin_toolkit_connect"
        )
    return pool


def pin(client: httpx2.AsyncClient, person: str) -> httpx2.AsyncClient:
    """``client`` with its direct connections held to checked public addresses."""
    pool = _pool(client)
    pool._network_backend = _PublicOnly(pool._network_backend, person)
    return client


def _install() -> None:
    import agno.tools.mcp.mcp as agno_mcp

    original = agno_mcp._build_fastmcp_client
    if getattr(original, "_ixora_pinned", False):
        return
    _pool(httpx2.AsyncClient())  # fail at boot, not at the first connect

    def build(transport: str, params: dict, *args: Any, **kwargs: Any) -> Any:
        person = params.pop(PIN, None)
        client = original(transport, params, *args, **kwargs)
        if person is None:
            return client
        http = client.transport
        factory = getattr(http, "httpx_client_factory", None)
        if factory is None:
            raise RuntimeError(
                f"{type(http).__name__} has no httpx_client_factory: cannot pin "
                "the toolkit's connection (update app._pin_toolkit_connect)"
            )
        http.httpx_client_factory = lambda **kw: pin(factory(**kw), person)
        return client

    build._ixora_pinned = True  # type: ignore[attr-defined]
    agno_mcp._build_fastmcp_client = build


_install()
