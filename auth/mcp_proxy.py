"""
MCP Auth Proxy
==============

Lightweight async reverse proxy that sits between Agno agents and the
IBM i MCP server. Injects per-user ``Authorization: Bearer <token>``
headers based on the current request context.

This allows **zero changes** to agent code — agents continue to use a
static ``MCP_URL`` pointing to this proxy, and the proxy transparently
adds the correct credentials for each user.

Context threading uses ``contextvars`` so the middleware can set the
MCP token and this proxy can read it, even across async boundaries.
"""

from __future__ import annotations

import contextvars
import logging
from os import getenv

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse
from starlette.routing import Mount, Route

logger = logging.getLogger(__name__)

# Context variable set by auth middleware, read by proxy
mcp_auth_token: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "mcp_auth_token", default=None
)

# Context variable for per-request MCP upstream URL override
mcp_upstream_override: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "mcp_upstream_override", default=None
)

# Default upstream MCP server URL
_UPSTREAM_URL = getenv("MCP_UPSTREAM_URL", "http://ibmi-mcp-server:3010")


def _get_upstream_base() -> str:
    """Get the upstream MCP server base URL (without trailing slash)."""
    override = mcp_upstream_override.get()
    base = override or _UPSTREAM_URL
    return base.rstrip("/")


async def _proxy_request(request: Request) -> Response:
    """Forward any request to the upstream MCP server with auth injection."""
    upstream_base = _get_upstream_base()

    # Reconstruct the target URL
    # The proxy is mounted at /mcp, so request.url.path starts with /mcp
    path = request.url.path
    query = str(request.url.query)
    target_url = f"{upstream_base}{path}"
    if query:
        target_url = f"{target_url}?{query}"

    # Read request body
    body = await request.body()

    # Build headers — forward everything except Host, add auth
    headers = dict(request.headers)
    headers.pop("host", None)
    headers.pop("Host", None)

    # Inject MCP auth token if available
    token = mcp_auth_token.get()
    if token:
        headers["authorization"] = f"Bearer {token}"

    async with httpx.AsyncClient(timeout=60.0) as client:
        try:
            upstream_resp = await client.request(
                method=request.method,
                url=target_url,
                headers=headers,
                content=body,
            )
        except httpx.ConnectError:
            logger.error("MCP proxy: cannot connect to upstream %s", upstream_base)
            return Response(
                content='{"error": "MCP server unavailable"}',
                status_code=502,
                media_type="application/json",
            )
        except httpx.TimeoutException:
            logger.error("MCP proxy: timeout connecting to %s", target_url)
            return Response(
                content='{"error": "MCP server timeout"}',
                status_code=504,
                media_type="application/json",
            )

    # Forward response headers (skip hop-by-hop)
    resp_headers = {
        k: v
        for k, v in upstream_resp.headers.items()
        if k.lower() not in ("transfer-encoding", "connection", "content-encoding")
    }

    return Response(
        content=upstream_resp.content,
        status_code=upstream_resp.status_code,
        headers=resp_headers,
        media_type=upstream_resp.headers.get("content-type"),
    )


async def _proxy_sse(request: Request) -> Response:
    """Forward SSE/streaming requests to the upstream MCP server."""
    upstream_base = _get_upstream_base()
    path = request.url.path
    query = str(request.url.query)
    target_url = f"{upstream_base}{path}"
    if query:
        target_url = f"{target_url}?{query}"

    body = await request.body()
    headers = dict(request.headers)
    headers.pop("host", None)
    headers.pop("Host", None)

    token = mcp_auth_token.get()
    if token:
        headers["authorization"] = f"Bearer {token}"

    client = httpx.AsyncClient(timeout=httpx.Timeout(60.0, read=300.0))

    try:
        upstream_resp = await client.send(
            client.build_request(
                method=request.method,
                url=target_url,
                headers=headers,
                content=body,
            ),
            stream=True,
        )
    except (httpx.ConnectError, httpx.TimeoutException) as exc:
        await client.aclose()
        logger.error("MCP proxy SSE: upstream error: %s", exc)
        return Response(
            content='{"error": "MCP server unavailable"}',
            status_code=502,
            media_type="application/json",
        )

    content_type = upstream_resp.headers.get("content-type", "")

    # If the response is SSE, stream it
    if "text/event-stream" in content_type:

        async def stream_body():
            try:
                async for chunk in upstream_resp.aiter_bytes():
                    yield chunk
            finally:
                await upstream_resp.aclose()
                await client.aclose()

        return StreamingResponse(
            stream_body(),
            status_code=upstream_resp.status_code,
            media_type="text/event-stream",
            headers={
                k: v
                for k, v in upstream_resp.headers.items()
                if k.lower()
                not in ("transfer-encoding", "connection", "content-encoding")
            },
        )

    # Non-streaming: read full response
    content = await upstream_resp.aread()
    await upstream_resp.aclose()
    await client.aclose()

    return Response(
        content=content,
        status_code=upstream_resp.status_code,
        media_type=content_type or "application/json",
    )


async def _health(request: Request) -> Response:
    """Health check for the proxy itself."""
    return Response(content='{"status": "ok"}', media_type="application/json")


# ---------------------------------------------------------------------------
# Starlette sub-application
# ---------------------------------------------------------------------------

# The proxy handles all paths under /mcp (which is the MCP endpoint)
# and also forwarding to /api/v1/auth/* for token management

mcp_proxy_app = Starlette(
    routes=[
        Route("/healthz", _health, methods=["GET"]),
        # Catch-all for /mcp and everything else
        Mount(
            "/",
            routes=[
                Route(
                    "/{path:path}",
                    _proxy_sse,
                    methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
                )
            ],
        ),
    ],
)
