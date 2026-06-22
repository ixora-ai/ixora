"""MCP execution backend — routes tool calls through ``ibmi-mcp-server``.

The toolkit subclasses ``MCPTools``, so the connection lifecycle
(``get_session_for_run`` / ``connect`` / ``timeout_seconds``) lives on the
toolkit and Agno drives it for static agents. This backend holds a
back-reference to the toolkit and reuses that machinery verbatim — the
static-agent connect/teardown path is byte-for-byte unchanged.
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any

from ..dispatch import error_envelope_from_exception, parse_mcp_result
from ..envelope import (
    RUNTIME_MCP_TIMEOUT,
    Envelope,
    Source,
    _error_envelope,
    elapsed_ms_since,
)
from .base import IBMiBackend

if TYPE_CHECKING:
    from ..toolkit import IBMiToolkit


class MCPBackend(IBMiBackend):
    """Dispatch through the MCP server, reusing the toolkit's MCPTools session."""

    def __init__(self, toolkit: IBMiToolkit) -> None:
        self._tk = toolkit

    async def _invoke(
        self, tool_name: str, params: dict[str, Any], run_context: Any
    ) -> Any:
        """Call one server tool, (re)connecting in this task if needed.

        A single shared instance backs every DB-rehydrated agent; because that
        instance is not in the agent's ``tools`` list, Agno never ``connect()``s
        it, and a session opened in one request's task is invalid in the next.
        So if the call fails because the session is missing or stale,
        re-establish it in **this** task (the correct anyio scope) and retry once.
        """
        tk = self._tk
        timeout = getattr(tk, "timeout_seconds", None) or 30
        try:
            session = await tk.get_session_for_run(run_context=run_context)
            return await asyncio.wait_for(session.call_tool(tool_name, params), timeout)
        except TimeoutError:
            # asyncio.wait_for cancels only the call_tool future, leaving the
            # session's stream intact, so dispatch gets a clean
            # RUNTIME_MCP_TIMEOUT instead of a raw CancelledError.
            raise
        except Exception:
            await tk.connect(force=True)
            session = await tk.get_session_for_run(run_context=run_context)
            return await asyncio.wait_for(session.call_tool(tool_name, params), timeout)

    async def dispatch(
        self,
        server_tool: str,
        params: dict[str, Any],
        *,
        label: str,
        run_context: Any,
    ) -> Envelope:
        """Call one MCP tool and normalize the response into an Envelope."""
        start = time.monotonic()
        try:
            result = await self._invoke(server_tool, params, run_context)
        except TimeoutError:
            return _error_envelope(
                label,
                RUNTIME_MCP_TIMEOUT,
                f"MCP call to '{server_tool}' timed out",
                source=Source.RUNTIME,
                elapsed_ms=elapsed_ms_since(start),
            )
        except Exception as exc:
            return error_envelope_from_exception(
                exc,
                command=label,
                server_tool=server_tool,
                elapsed_ms=elapsed_ms_since(start),
            )
        return parse_mcp_result(result, label, elapsed_ms_since(start))
