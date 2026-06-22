"""The execution-backend seam for :class:`~agents.tools.ibmi.toolkit.IBMiToolkit`.

The toolkit owns the progressive-disclosure surface, per-call scope, preflight
validation, and HITL gating — the security boundary. A backend owns only the
final transport: turning one ``(server_tool, params)`` call into a normalized
:class:`~agents.tools.ibmi.envelope.Envelope`. Two backends implement this seam:

- :class:`~agents.tools.ibmi.backends.mcp.MCPBackend` routes through
  ``ibmi-mcp-server`` (every static / curated agent).
- :class:`~agents.tools.ibmi.backends.cli.CLIBackend` shells out to the bundled
  ``ibmi`` binary (Agent-Builder agents only).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from ..envelope import Envelope


class IBMiBackend(ABC):
    """Dispatch one tool call and return a normalized Envelope."""

    @abstractmethod
    async def dispatch(
        self,
        server_tool: str,
        params: dict[str, Any],
        *,
        label: str,
        run_context: Any,
    ) -> Envelope:
        """Execute one tool call and normalize the result into an Envelope.

        ``server_tool`` is the MCP server tool name (or the YAML tool name for
        ``run_tool``); ``params`` is the MCP-shaped argument dict; ``label`` is
        the toolkit method recorded in ``ixora.tool`` (e.g. ``run_cl``).
        Implementations MUST return a fully-formed Envelope for both success and
        failure — they never raise.
        """
        raise NotImplementedError
