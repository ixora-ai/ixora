"""Extend AgentOS MCP server with agent skill resources.

Intercepts Agno's get_mcp_server to add an AgentSkillsProvider to the
FastMCP instance, exposing agent capabilities as discoverable MCP resources.

Pattern follows existing monkey-patches in app/_startup.py.
"""

from typing import Any

import agno.os.mcp as _agno_mcp

_original_get_mcp_server = _agno_mcp.get_mcp_server


def _patched_get_mcp_server(os: Any) -> Any:
    """Wrap get_mcp_server to inject skill resources."""
    from agents.skills import AgentSkillsProvider

    # Capture the FastMCP instance by temporarily subclassing it.
    # get_mcp_server creates FastMCP internally; we intercept that call.
    _OrigFM = _agno_mcp.FastMCP
    captured_mcp: Any = None

    class _CaptureFastMCP(_OrigFM):  # type: ignore[valid-type, misc]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            nonlocal captured_mcp
            captured_mcp = self

    _agno_mcp.FastMCP = _CaptureFastMCP  # type: ignore[misc, attr-defined]
    try:
        result = _original_get_mcp_server(os)
    finally:
        _agno_mcp.FastMCP = _OrigFM  # type: ignore[misc, attr-defined]

    # Inject skill resources after the server is built.
    # FastMCP resolves providers at request time, so adding after
    # http_app() is safe.
    if captured_mcp and getattr(os, "agents", None):
        provider = AgentSkillsProvider(
            agents=os.agents,
            teams=getattr(os, "teams", None),
            workflows=getattr(os, "workflows", None),
        )
        captured_mcp.add_provider(provider)

    return result


_agno_mcp.get_mcp_server = _patched_get_mcp_server  # type: ignore[assignment]
