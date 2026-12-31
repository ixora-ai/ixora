"""Toolkits on a running agent: agno ``MCPTools`` with ixora's guard and credentials.

:func:`toolkits_for_refs` turns the ``dependencies.toolkits`` marker the
manifest compiler writes into the tools a loaded agent carries (the load hook
in ``app._agent_load`` calls it). Each stored toolkit becomes a fresh
:class:`IxoraMCPTools`, never cached: agno connects it when a run starts
(``connect_mcp_tools``, only while it is not initialized) and closes it, with
the per-run sessions its header provider opened, when the run ends
(``disconnect_mcp_tools``). ``builtin:web`` becomes the web provider's tools,
and ``builtin:slack`` agno's ``SlackTools`` on the instance's ``SLACK_TOKEN``,
narrowed by the marker.

A personal toolkit attaches only while its owner is enabled and applied the
config the agent was built from; an instance toolkit and ``web`` always
attach, and ``slack`` while ``SLACK_TOKEN`` is set.

Before connecting, :class:`IxoraMCPTools` checks the URL again
(:func:`toolkits.ssrf.check_url`, private addresses only for an instance
toolkit or an enabled admin's own) and reveals the header values once. Every
connection of a toolkit without private reach (the handshake and agno's
per-run sessions) then dials only an address it resolved and found public
(``app._pin_toolkit_connect``). A
refusal raises from ``connect``; agno logs it and the run goes on without the
toolkit. The values are cached on the instance for its one run: every session
it opens (the handshake and agno's per-run sessions) sends them to the same
checked URL.

Loading an agent never connects, and neither does listing it. agno's list and
detail routes describe an agent's tools by building its run-time tool list,
which connects every MCP toolkit and leaves the session open (only a run closes
it). While :data:`describing` is set (``app._describe_no_connect`` sets it
around agno's ``AgentResponse.from_agent`` and ``TeamResponse.from_team``),
``connect`` returns without connecting, revealing a value, or checking the
URL; the toolkit lists no functions.

The reveal happens in ``connect``, which agno calls with no run context
(``connect_mcp_tools``), and the handshake needs the values, so its vault
audit row names the agent but not the run.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Sequence
from contextvars import ContextVar
from typing import Any
from uuid import UUID

from agno.tools.mcp import MCPTools

from app._pin_toolkit_connect import PIN
from toolkits.service import (
    PERSONAL,
    SLACK_ID,
    WEB_ID,
    StoredToolkit,
    get_toolkits_service,
    slack_configured,
)
from toolkits.ssrf import check_url

logger = logging.getLogger(__name__)

# run id (None at connect) -> {header name: value}
HeaderSource = Callable[[str | None], dict[str, str]]

# True while agno describes an agent or team for a listing: connect is a no-op.
describing: ContextVar[bool] = ContextVar("ixora_describing_tools", default=False)


class IxoraMCPTools(MCPTools):
    """One stored toolkit, filtered for one agent."""

    def __init__(
        self,
        stored: StoredToolkit,
        *,
        include_tools: list[str] | None,
        exclude_tools: list[str],
        confirm: list[str],
        tool_name_prefix: str | None,
        headers: HeaderSource | None,
        allow_private: bool | None = None,
    ) -> None:
        toolkit = stored.toolkit
        self._allow_private = (
            stored.allow_private if allow_private is None else allow_private
        )
        self._owner = toolkit.owner or ""  # whose lookups the URL counts against
        self._headers = headers
        self._header_values: dict[str, str] | None = None
        super().__init__(
            name=toolkit.name,
            url=toolkit.url,
            transport=toolkit.transport,  # type: ignore[arg-type]
            include_tools=include_tools,
            exclude_tools=exclude_tools,
            requires_confirmation_tools=confirm,
            tool_name_prefix=tool_name_prefix,
            timeout_seconds=toolkit.timeout_seconds or 30,
            header_provider=self._provide_headers if headers is not None else None,
        )
        # agno's finalizer refers to the toolkit, so none would ever be freed
        # (#391). It does nothing else: agno sets no task for it to cancel.
        self._cleanup_finalizer.detach()

    def _provide_headers(
        self, run_context: Any = None, agent: Any = None
    ) -> dict[str, str]:
        """agno's ``header_provider``: the stored values, revealed once."""
        if self._header_values is None:
            assert self._headers is not None
            self._header_values = self._headers(getattr(run_context, "run_id", None))
        return self._header_values

    def _connection_params(self, extra_headers: dict | None = None) -> dict:
        """agno's parameters for each connection it opens, marked to be held
        to checked public addresses unless the toolkit may reach private ones."""
        params = super()._connection_params(extra_headers)
        if not self._allow_private:
            params[PIN] = self._owner
        return params

    async def connect(self, force: bool = False) -> None:  # type: ignore[override]
        if describing.get():
            return
        if force or not self.initialized:
            assert self.url is not None
            await asyncio.to_thread(
                check_url,
                self.url,
                person=self._owner,
                allow_private=self._allow_private,
            )
            if self._headers is not None and self._header_values is None:
                # Off the event loop, and raising: agno would connect without
                # the headers if the provider failed inside its own call.
                await asyncio.to_thread(self._provide_headers)
        await super().connect(force)


def _merged(stored: list[str] | None, narrowed: list[str] | None) -> list[str] | None:
    """The include list both sides allow: the intersection when both are set."""
    if stored is None:
        return narrowed
    if narrowed is None:
        return stored
    return [name for name in stored if name in narrowed]


def _union(*lists: Sequence[str]) -> list[str]:
    return list(dict.fromkeys(name for names in lists for name in names))


def _build(
    entry: dict[str, Any], applied_by: str | None, agent_id: str | None
) -> list[Any]:
    if entry.get("id") == WEB_ID:
        from agents.utils.web_context import web_tools

        return web_tools()
    if entry.get("id") == SLACK_ID:
        if not slack_configured():
            logger.warning(
                "Agent %r: toolkit 'slack' is not configured (SLACK_TOKEN is "
                "not set); skipped",
                agent_id,
            )
            return []
        from agents.utils.toolsets import slack_tools

        return [
            slack_tools(
                include_tools=entry.get("include_tools"),
                exclude_tools=entry.get("exclude_tools") or [],
                confirm=entry.get("confirm") or [],
            )
        ]
    service = get_toolkits_service()
    stored = service.by_id(UUID(str(entry["id"])))
    name = entry.get("name")
    if stored is None:
        logger.warning("Agent %r: toolkit %r no longer exists; skipped", agent_id, name)
        return []
    toolkit = stored.toolkit
    if stored.suspended:
        # As a source on a disabled owner's connection refuses: the owner's
        # credential is not lent while they are disabled.
        logger.warning(
            "Agent %r: toolkit %r belongs to %s, who is disabled; skipped",
            agent_id,
            toolkit.name,
            toolkit.owner,
        )
        return []
    if toolkit.scope == PERSONAL and toolkit.owner != applied_by:
        logger.warning(
            "Agent %r: toolkit %r is %s's personal toolkit and the config was "
            "applied by %s; skipped",
            agent_id,
            toolkit.name,
            toolkit.owner,
            applied_by or "no one",
        )
        return []

    def headers(run_id: str | None) -> dict[str, str]:
        from runtime.resolve import acting_principal

        return service.reveal_headers(
            stored, actor=acting_principal(), agent_id=agent_id, run_id=run_id
        )

    return [
        IxoraMCPTools(
            stored,
            include_tools=_merged(toolkit.include_tools, entry.get("include_tools")),
            exclude_tools=_union(
                toolkit.exclude_tools, entry.get("exclude_tools") or []
            ),
            confirm=_union(toolkit.confirm, entry.get("confirm") or []),
            tool_name_prefix=toolkit.tool_name_prefix,
            headers=headers if toolkit.header_names else None,
        )
    ]


def toolkits_for_refs(
    refs: list[dict[str, Any]], *, applied_by: str | None, agent_id: str | None
) -> list[Any]:
    """The tools of every toolkit in a compiled ``dependencies.toolkits``
    marker that still exists: instance toolkits, ``web``, ``slack`` while it
    is configured, and ``applied_by``'s own personal toolkits while they are
    enabled. A failing entry is logged and skipped."""
    tools: list[Any] = []
    for entry in refs:
        try:
            tools += _build(entry, applied_by, agent_id)
        except Exception:  # noqa: BLE001 — one bad toolkit must not break the load
            logger.exception(
                "Agent %r: could not attach toolkit %r", agent_id, entry.get("name")
            )
    return tools
