"""Unit tests for IBMiToolkit.connect() in ibmi auth mode.

Tier 1 — no infrastructure. In ibmi mode the toolkit must connect only when a
per-request token is available: at app startup (no token) it must NOT open the
eager MCP connection (which would 401 without a token and crash the lifespan);
inside a run (token in the contextvar) the real connect runs so self.session
carries the request's token. None mode keeps the eager connect.
"""

from __future__ import annotations

import asyncio

import agno.tools.mcp as agno_mcp

from agents.tools.ibmi import toolkit as tk_mod
from agents.tools.ibmi.toolkit import IBMiToolkit
from auth.context import mcp_auth_token


def _patch_super_connect(monkeypatch) -> dict[str, bool]:
    called = {"super": False}

    async def fake_connect(self, force: bool = False) -> None:  # noqa: ANN001
        called["super"] = True

    monkeypatch.setattr(agno_mcp.MCPTools, "connect", fake_connect)
    return called


def test_connect_skips_at_startup_without_token(monkeypatch) -> None:
    monkeypatch.setattr(tk_mod, "MCP_AUTH_MODE", "ibmi")
    called = _patch_super_connect(monkeypatch)

    tk = IBMiToolkit(backend="cli")
    asyncio.run(tk.connect())  # no token set → startup

    assert called["super"] is False  # no eager startup connection → no 401 crash
    assert tk._initialized is True
    assert "list_schemas" in tk.functions  # own methods still registered offline


def test_connect_runs_real_connect_with_token(monkeypatch) -> None:
    monkeypatch.setattr(tk_mod, "MCP_AUTH_MODE", "ibmi")
    called = _patch_super_connect(monkeypatch)

    tk = IBMiToolkit(backend="cli")
    token = mcp_auth_token.set("fake-bearer-token")  # simulate inside-a-run
    try:
        asyncio.run(tk.connect())
    finally:
        mcp_auth_token.reset(token)

    assert called["super"] is True  # token present → real connect (self.session)


def test_connect_uses_real_connect_in_none_mode(monkeypatch) -> None:
    monkeypatch.setattr(tk_mod, "MCP_AUTH_MODE", "none")
    called = _patch_super_connect(monkeypatch)

    tk = IBMiToolkit(backend="cli")
    asyncio.run(tk.connect())

    assert called["super"] is True  # static mode keeps the eager connect
