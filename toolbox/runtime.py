"""Toolbox tools on a loaded agent: one agno ``MCPTools`` per agent.

:func:`attach` (called by the load hook in ``app._agent_load``) appends a
:class:`ToolboxMCPTools` to a manifest agent whose ``dependencies.toolbox``
names a Toolbox source. The toolkit talks to the agent's own child
(:mod:`toolbox.supervisor`), so the tool names need no prefix.

Only the manifest decides what pauses for approval: a tool with
``confirm: true`` and every name in a prebuilt entry's ``confirm`` list go to
agno's ``requires_confirmation_tools``. Ixora adds no SQL check and no
implicit confirmation; what a call can do is decided by the attached tools
and the database login (``.project/ixora-tb/PLAN.md`` section 0).

``connect`` is a no-op while an agent is described for a listing
(:data:`toolkits.runtime.describing`, set by ``app._describe_no_connect``), so
listing an agent neither starts its child nor leaves a session open.
Otherwise it starts the child when needed, points the toolkit at its port and
connects.

The child listens on 127.0.0.1, which a proxy cannot reach, so every agno
MCP client for a loopback URL is built to ignore ``HTTP_PROXY`` and the other
proxy variables (:func:`_install_loopback_no_proxy`): tool calls and their
rows never leave the container.

:func:`run_refusal` is the run guard's Toolbox check (``runtime.guard``),
before agno loads anything, for a new run and for a continued one, of an agent
or of a stored team with a Toolbox member: 502 ``toolbox_unavailable`` when a
child cannot start (501 ``toolbox_not_installed`` without the binary), and 409
``sources_changed`` for a run pinned to a version whose Toolbox sources or
tools differ from the current version's, because the agent's one child serves
the current version.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
from collections.abc import Iterator
from typing import Any
from urllib.parse import urlsplit

from agno.tools.mcp import MCPTools

from toolbox.render import IBMI, resolve_prebuilt
from toolbox.service import (
    ToolboxError,
    ToolboxNotInstalled,
    get_supervisor,
)

logger = logging.getLogger(__name__)

# MCPTools wants a URL up front; connect() sets the child's real one.
_UNSET_URL = "http://127.0.0.1:0/mcp"


class ToolboxMCPTools(MCPTools):
    """The Toolbox tools of one agent, served by its child process."""

    def __init__(self, agent_id: str, *, confirm: list[str]) -> None:
        super().__init__(
            name="toolbox",
            url=_UNSET_URL,
            transport="streamable-http",
            requires_confirmation_tools=confirm,
            timeout_seconds=60,
        )
        self.agent_id = agent_id

    async def connect(self, force: bool = False) -> bool:  # type: ignore[override]
        from toolkits.runtime import describing

        if describing.get():
            return False
        port = await asyncio.to_thread(get_supervisor().ensure, self.agent_id)
        url = f"http://127.0.0.1:{port}/mcp"
        if url != self.url:
            self.url = url
            force = force or self.initialized
        return await super().connect(force)


def toolbox_marker(data: dict[str, Any]) -> dict[str, Any] | None:
    """The config's ``dependencies.toolbox`` when it names a Toolbox source."""
    marker = ((data or {}).get("dependencies") or {}).get("toolbox")
    if not isinstance(marker, dict):
        return None
    sources = marker.get("sources") or {}
    if not any(
        isinstance(doc, dict) and doc.get("type") != IBMI for doc in sources.values()
    ):
        return None
    return marker


def confirm_tools(marker: dict[str, Any]) -> list[str]:
    """The Toolbox tools that pause for approval, from the manifest alone."""
    sources = marker.get("sources") or {}
    names = [
        name
        for name, doc in (marker.get("tools") or {}).items()
        if isinstance(doc, dict)
        and doc.get("confirm") is True
        and (sources.get(doc.get("source")) or {}).get("type") not in (None, IBMI)
    ]
    for attached in resolve_prebuilt(sources, marker.get("prebuilt") or []).values():
        names += attached.confirm
    return list(dict.fromkeys(names))


def attach(agent: Any, data: dict[str, Any]) -> None:
    """Append the agent's :class:`ToolboxMCPTools` when its manifest has a
    Toolbox source. Only manifest-managed configs are read."""
    from runtime.agents import is_manifest_managed

    marker = toolbox_marker(data)
    if marker is None or not is_manifest_managed((data or {}).get("metadata")):
        return
    agent_id = (data or {}).get("id") or getattr(agent, "id", None)
    if not agent_id:
        raise ValueError("a Toolbox agent needs an id")
    if agent.tools is not None and not isinstance(agent.tools, list):
        raise TypeError("the agent's tools are not a list")
    agent.tools = [
        *(agent.tools or []),
        ToolboxMCPTools(str(agent_id), confirm=confirm_tools(marker)),
    ]


def toolbox_tools(agent: Any) -> ToolboxMCPTools | None:
    """The agent's :class:`ToolboxMCPTools`, if it has one."""
    for tool in getattr(agent, "tools", None) or []:
        if isinstance(tool, ToolboxMCPTools):
            return tool
    return None


# ---------------------------------------------------------------------------
# The run guard's check
# ---------------------------------------------------------------------------


def _stored_marker(config: Any) -> dict[str, Any] | None:
    """A stored config's Toolbox marker, for a manifest-managed config only."""
    from runtime.agents import is_manifest_managed

    if not isinstance(config, dict) or not is_manifest_managed(config.get("metadata")):
        return None
    return toolbox_marker(config)


def _team_agents(team_id: str, seen: set[str]) -> Iterator[str]:
    """The agent ids a stored team's current version names, nested teams
    included (code-defined teams carry no Toolbox agent)."""
    from db.session import get_postgres_db

    if team_id in seen:
        return
    seen.add(team_id)
    row = get_postgres_db().get_config(team_id)
    config = (row or {}).get("config") or {}
    for member in config.get("members") or []:
        if not isinstance(member, dict):
            continue
        if member.get("type") == "agent" and member.get("agent_id"):
            yield str(member["agent_id"])
        elif member.get("type") == "team" and member.get("team_id"):
            yield from _team_agents(str(member["team_id"]), seen)


def run_refusal(kind: str, component_id: str, version: str | None = None) -> Any:
    """The refusal (an :class:`app.errors.ApiError`) of a run of
    ``/{kind}/{component_id}`` that cannot have its Toolbox tools, else None.
    ``version`` is an agent run's pinned version (agno's ``version`` field).
    Starts each child it needs, so call it off the event loop."""
    from app.errors import ApiError
    from db.session import get_postgres_db
    from runtime.agents import stored_agent

    if kind == "agents":
        agent_ids = [component_id]
    elif kind == "teams":
        agent_ids = list(dict.fromkeys(_team_agents(component_id, set())))
    else:
        return None
    for agent_id in agent_ids:
        current = stored_agent(agent_id)
        if current is None:
            continue
        marker = _stored_marker(current.config)
        if kind == "agents" and version and version.isdigit():
            pinned = int(version)
            if pinned != current.version:
                row = get_postgres_db().get_config(agent_id, version=pinned)
                old = _stored_marker((row or {}).get("config"))
                if old is not None and old != marker:
                    return ApiError(
                        409,
                        "sources_changed",
                        f"Version {pinned} of '{agent_id}' declares other Toolbox "
                        "sources or tools than the current version, and the "
                        "agent's Toolbox process serves the current version. "
                        "Run the current version, or apply that version's "
                        "manifest.",
                    )
        if marker is None:
            continue
        try:
            get_supervisor().ensure(agent_id)
        except ToolboxNotInstalled as exc:
            return ApiError(501, "toolbox_not_installed", exc.detail)
        except ToolboxError as exc:
            return ApiError(502, "toolbox_unavailable", exc.detail)
    return None


# ---------------------------------------------------------------------------
# Loopback MCP clients ignore proxies
# ---------------------------------------------------------------------------


def _loopback(url: Any) -> bool:
    host = urlsplit(url).hostname if isinstance(url, str) else None
    if host is None:
        return False
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _no_proxy(factory: Any) -> Any:
    """``factory`` (agno's httpx client factory) building the same client
    with ``trust_env=False``: no proxy variable applies."""
    import httpx2

    def build(**kwargs: Any) -> Any:
        made = factory(**kwargs)  # for the timeouts agno chose
        return httpx2.AsyncClient(
            headers=kwargs.get("headers"),
            auth=kwargs.get("auth"),
            timeout=made.timeout,
            follow_redirects=bool(kwargs.get("follow_redirects", False)),
            trust_env=False,
        )

    return build


def _install_loopback_no_proxy() -> None:
    """Wrap agno's ``_build_fastmcp_client`` (every MCPTools connection goes
    through it) so an HTTP client for a loopback URL ignores proxies. Stops
    the import when agno no longer builds its clients there."""
    import agno.tools.mcp.mcp as mcp_module

    sentinel = "_ixora_loopback_no_proxy"
    if getattr(mcp_module, sentinel, False):
        return
    original = getattr(mcp_module, "_build_fastmcp_client", None)
    if original is None:
        raise RuntimeError(
            "agno.tools.mcp.mcp._build_fastmcp_client is gone: the Toolbox "
            "child's MCP client could go through a proxy (toolbox.runtime)"
        )

    def build(transport: Any, params: dict[str, Any], *args: Any, **kwargs: Any) -> Any:
        client = original(transport, params, *args, **kwargs)
        if transport in ("streamable-http", "sse") and _loopback(params.get("url")):
            made = client.transport
            factory = getattr(made, "httpx_client_factory", None)
            if factory is None:
                raise RuntimeError(
                    "agno no longer gives its MCP transport an httpx client "
                    "factory (toolbox.runtime)"
                )
            made.httpx_client_factory = _no_proxy(factory)
        return client

    mcp_module._build_fastmcp_client = build  # type: ignore[assignment]
    setattr(mcp_module, sentinel, True)


_install_loopback_no_proxy()
