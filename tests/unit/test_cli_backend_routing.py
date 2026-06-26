"""Unit tests for connection-aware routing in the CLI execution backend.

Tier 1 — no infrastructure. Verifies that in ibmi auth mode the backend injects
the per-request connection's credentials as ``DB2i_*`` (and keeps scrubbing
``MCP_AUTH_MODE``), and leaves the child env untouched outside ibmi mode.
"""

from __future__ import annotations

from agents.tools.ibmi.backends import cli
from auth.context import mcp_ibmi_credentials

_CREDS = {
    "host": "prod.example.com",
    "port": "8076",
    "user": "QPROD",
    "password": "secret",
}


def test_child_env_injects_db2i_in_ibmi_mode(monkeypatch) -> None:
    monkeypatch.setattr(cli, "MCP_AUTH_MODE", "ibmi")
    monkeypatch.setenv("MCP_AUTH_MODE", "ibmi")  # present in parent env
    monkeypatch.setenv("IBMI_SYSTEM", "some-default")  # competing resolver tier
    token = mcp_ibmi_credentials.set(_CREDS)
    try:
        env = cli._child_env()
    finally:
        mcp_ibmi_credentials.reset(token)

    assert env["DB2i_HOST"] == "prod.example.com"
    assert env["DB2i_USER"] == "QPROD"
    assert env["DB2i_PASS"] == "secret"
    # MCP_AUTH_MODE is always scrubbed from the child env.
    assert "MCP_AUTH_MODE" not in env
    # IBMI_SYSTEM is dropped when routed so DB2i_* wins the CLI resolver.
    assert "IBMI_SYSTEM" not in env


def test_child_env_no_injection_in_none_mode(monkeypatch) -> None:
    monkeypatch.setattr(cli, "MCP_AUTH_MODE", "none")
    token = mcp_ibmi_credentials.set(_CREDS)
    try:
        env = cli._child_env()
    finally:
        mcp_ibmi_credentials.reset(token)

    assert "DB2i_HOST" not in env


def test_child_env_no_injection_without_connection(monkeypatch) -> None:
    monkeypatch.setattr(cli, "MCP_AUTH_MODE", "ibmi")
    # No connection selected -> contextvar unset -> no DB2i_* injected.
    env = cli._child_env()
    assert "DB2i_HOST" not in env
