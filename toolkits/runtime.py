"""Toolkits on a running agent: agno ``MCPTools`` with ixora's guard and credentials.

:func:`toolkits_for_refs` turns the ``dependencies.toolkits`` marker the
manifest compiler writes into the tools a loaded agent carries (the load hook
in ``app._agent_load`` calls it). Each stored toolkit becomes a fresh
:class:`IxoraMCPTools`, never cached: agno connects it when a run starts
(``connect_mcp_tools``, only while it is not initialized) and closes it, with
the per-run sessions its header provider opened, when the run ends
(``disconnect_mcp_tools``). ``builtin:web`` becomes the web provider's tools.

Before connecting, :class:`IxoraMCPTools` checks the URL again
(:func:`toolkits.ssrf.check_url`, private addresses only for an admin's
toolkit) and reveals the owner's header values once. A refusal raises from
``connect``; agno logs it and the run goes on without the toolkit. The values
are cached on the instance for its one run: every session it opens (the
handshake and agno's per-run sessions) sends them to the same checked URL.
Loading an agent never connects, so a listing never reveals a value.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Sequence
from typing import Any
from uuid import UUID

from agno.tools.mcp import MCPTools

from toolkits.service import (
    WEB_ID,
    StoredToolkit,
    get_toolkits_service,
    usable,
)
from toolkits.ssrf import check_url

logger = logging.getLogger(__name__)

# run id (None at connect) -> {header name: value}
HeaderSource = Callable[[str | None], dict[str, str]]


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
    ) -> None:
        toolkit = stored.toolkit
        self._allow_private = stored.owner_is_admin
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

    def _provide_headers(
        self, run_context: Any = None, agent: Any = None
    ) -> dict[str, str]:
        """agno's ``header_provider``: the owner's values, revealed once."""
        if self._header_values is None:
            assert self._headers is not None
            self._header_values = self._headers(getattr(run_context, "run_id", None))
        return self._header_values

    async def connect(self, force: bool = False) -> None:  # type: ignore[override]
        if force or not self.initialized:
            assert self.url is not None
            await asyncio.to_thread(
                check_url, self.url, allow_private=self._allow_private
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
    service = get_toolkits_service()
    stored = service.by_id(UUID(str(entry["id"])))
    name = entry.get("name")
    if stored is None:
        logger.warning("Agent %r: toolkit %r no longer exists; skipped", agent_id, name)
        return []
    toolkit = stored.toolkit
    if stored.owner_disabled:
        # As a binding on a disabled owner's connection refuses: the owner's
        # credential is not lent while they are disabled.
        logger.warning(
            "Agent %r: toolkit %r belongs to %s, who is disabled; skipped",
            agent_id,
            toolkit.name,
            toolkit.owner,
        )
        return []
    admin = applied_by is not None and service.is_admin(applied_by)
    if not usable(toolkit, applied_by, admin):
        logger.warning(
            "Agent %r: toolkit %r belongs to %s, is not shared, and %s may not "
            "use it; skipped",
            agent_id,
            toolkit.name,
            toolkit.owner,
            applied_by or "no applier",
        )
        return []

    def headers(run_id: str | None) -> dict[str, str]:
        from auth.context import current_principal

        return service.reveal_headers(
            stored, actor=current_principal.get(), agent_id=agent_id, run_id=run_id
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
    marker that ``applied_by`` may still use and whose owner is enabled; a
    failing entry is logged and skipped."""
    tools: list[Any] = []
    for entry in refs:
        try:
            tools += _build(entry, applied_by, agent_id)
        except Exception:  # noqa: BLE001 — one bad toolkit must not break the load
            logger.exception(
                "Agent %r: could not attach toolkit %r", agent_id, entry.get("name")
            )
    return tools
