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
or of a stored team or workflow with a Toolbox agent: 502
``toolbox_unavailable`` when a child cannot start (501
``toolbox_not_installed`` without the binary), and 409 ``sources_changed``
when the run would load an agent at a version whose Toolbox sources or tools
differ from the current version's, because the agent's one child serves the
current version. That version is the one the run pins (``version``, read as
agno reads it: :func:`pinned_version`), the one a continued run is stamped
with (:func:`stamped_version`), or the one a team's or workflow's link pins
for its member or step.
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


# The links agno writes for a team's members and a workflow's steps: each pins
# its child at a version (None: the child's current version).
_LINK_KINDS = frozenset({"member", "step_agent", "step_team", "step_workflow"})
_KIND_TYPES = {"teams": "team", "workflows": "workflow"}


def pinned_version(value: str | None) -> int | None:
    """A run's ``version`` form field as agno reads it (a pydantic ``int`` in
    lax mode: ``" 1"``, ``"1.0"`` and ``"+1"`` are 1), or None when it is
    absent or not an integer, which agno answers itself (422)."""
    from pydantic import TypeAdapter, ValidationError

    if value is None:
        return None
    try:
        return TypeAdapter(int).validate_python(value)
    except ValidationError:
        return None


def stamped_version(
    kind: str, run_id: str, session_id: str | None, user_id: str | None
) -> int | None:
    """The version agno continues run ``run_id`` on: the one stamped on the
    run when it started pinned (agno's ``stamped_component_version``), else
    None (the current version). None too when the session or the run is not
    the caller's to read; agno answers that continue itself."""
    from agno.db.base import SessionType
    from agno.os.utils import stamped_component_version

    from db.session import get_postgres_db

    if not session_id:
        return None
    session_type = {
        "agents": SessionType.AGENT,
        "teams": SessionType.TEAM,
        "workflows": SessionType.WORKFLOW,
    }[kind]
    session = get_postgres_db().get_session(
        session_id, session_type=session_type, user_id=user_id
    )
    get_run = getattr(session, "get_run", None)
    run = get_run(run_id) if callable(get_run) else None
    return stamped_component_version(run)


def _references(config: Any) -> Iterator[tuple[str, str]]:
    """Each ``(kind, id)`` a stored team's or workflow's config names: its
    members and steps (``agent_id``, ``team_id``, ``workflow_id``), at any
    depth."""
    if isinstance(config, dict):
        for key, kind in (
            ("agent_id", "agent"),
            ("team_id", "team"),
            ("workflow_id", "workflow"),
        ):
            if isinstance(config.get(key), str) and config[key]:
                yield kind, config[key]
        for value in config.values():
            yield from _references(value)
    elif isinstance(config, list):
        for value in config:
            yield from _references(value)


def _runs_agents(
    component_id: str, version: int | None, seen: set[tuple[str, int | None]]
) -> Iterator[tuple[str, int | None]]:
    """The agents a version of a stored team or workflow runs (``version``
    None: its current one), each with the version agno loads it at: the one
    its link pins, else None (current). Nested teams and workflows count, at
    their pinned versions, as agno's loaders read them."""
    from db.session import get_postgres_db

    if (component_id, version) in seen:
        return
    seen.add((component_id, version))
    db = get_postgres_db()
    row = db.get_config(component_id, version=version)
    if row is None:
        return
    linked: set[str] = set()
    for link in db.get_links(component_id, row["version"]) or []:
        child = link.get("child_component_id")
        if link.get("link_kind") not in _LINK_KINDS or not child:
            continue
        linked.add(child)
        pinned = link.get("child_version")
        child_type = str((db.get_component(child) or {}).get("component_type"))
        if child_type == "agent":
            yield child, pinned
        elif child_type in ("team", "workflow"):
            yield from _runs_agents(child, pinned, seen)
    # A member or step saved without a link loads at its current version.
    for kind, child in _references(row.get("config")):
        if child in linked:
            continue
        if kind == "agent":
            yield child, None
        else:
            yield from _runs_agents(child, None, seen)


def runs_agents(component_id: str) -> list[tuple[str, int | None]]:
    """The agents the current version of a stored team or workflow runs,
    once each (:func:`_runs_agents`)."""
    return list(dict.fromkeys(_runs_agents(component_id, None, set())))


def _changed(kind: str, component_id: str, agent_id: str, pinned: int) -> Any:
    from app.errors import ApiError

    if kind == "agents":
        fix = "Run the current version, or apply that version's manifest."
    else:
        noun = _KIND_TYPES[kind]
        fix = (
            f"Run the {noun}'s current version, or save the {noun} again so "
            "it pins the agent's current version."
        )
    runs = (
        f"Version {pinned} of '{agent_id}'"
        if kind == "agents"
        else f"{_KIND_TYPES[kind].capitalize()} '{component_id}' runs version "
        f"{pinned} of '{agent_id}', which"
    )
    return ApiError(
        409,
        "sources_changed",
        f"{runs} declares other Toolbox sources or tools than the agent's "
        "current version, and the agent's Toolbox process serves the current "
        f"version. {fix}",
    )


def _served(config: Any) -> Any:
    """What a pinned run of a stored config needs to match the current
    version: its Toolbox marker and its ``dependencies.sources`` (each
    source's connection and access); None for neither."""
    from runtime.agents import is_manifest_managed

    if not isinstance(config, dict) or not is_manifest_managed(config.get("metadata")):
        return None
    sources = (config.get("dependencies") or {}).get("sources")
    marker = toolbox_marker(config)
    if marker is None and not sources:
        return None
    return marker, sources or {}


def needs_apply(config: Any) -> bool:
    """Whether a stored config is an ixora/v3 version compiled before its
    sources were recorded (no ``dependencies.sources``), or before its IBM i
    tools named the source each runs on (an ibmi source and no
    ``dependencies.ibmi_tool_sources``): it runs only once its manifest is
    applied again. An ixora/v2 version is never checked."""
    from runtime.agents import ixora_metadata, is_manifest_managed

    if not isinstance(config, dict) or not is_manifest_managed(config.get("metadata")):
        return False
    if ixora_metadata(config).get("manifest") != "ixora/v3":
        return False
    dependencies = config.get("dependencies")
    if not isinstance(dependencies, dict) or "sources" not in dependencies:
        return True
    sources = dependencies.get("sources")
    ibmi = isinstance(sources, dict) and any(
        isinstance(s, dict) and s.get("type") == IBMI for s in sources.values()
    )
    return ibmi and "ibmi_tool_sources" not in dependencies


def needs_apply_refusal(agent_id: str) -> Any:
    """409 ``agent_needs_apply`` (an :class:`app.errors.ApiError`)."""
    from app.errors import ApiError

    return ApiError(
        409,
        "agent_needs_apply",
        f"Agent {agent_id} was applied before its sources were stored with the "
        "version. Apply its manifest again.",
        agent=agent_id,
    )


def schedule_refusal(kind: str, component_id: str, user_id: str | None) -> Any:
    """The refusal of a schedule that runs ``/{kind}/{component_id}`` at
    its current version: the first refusal
    (:func:`runtime.guard.connection_refusal`) of an agent it runs, else
    None."""
    from db.session import get_postgres_db
    from runtime.agents import stored_agent
    from runtime.guard import connection_refusal

    if kind == "agents":
        runners: list[tuple[str, int | None]] = [(component_id, None)]
    elif kind in _KIND_TYPES:
        if get_postgres_db().get_component(component_id, user_id=user_id) is None:
            return None
        runners = list(dict.fromkeys(_runs_agents(component_id, None, set())))
    else:
        return None
    for agent_id, _ in runners:
        current = stored_agent(agent_id, user_id)
        refusal = (
            None if current is None else connection_refusal(agent_id, current.config)
        )
        if refusal is not None:
            return refusal
    return None


def run_refusal(
    kind: str,
    component_id: str,
    version: int | None = None,
    user_id: str | None = None,
) -> Any:
    """The refusal (an :class:`app.errors.ApiError`) of a run of
    ``/{kind}/{component_id}`` that cannot have its Toolbox tools, else None.

    ``version`` is the version the run loads (a pinned run's, or the one a
    continued run is stamped with; None: the current one). ``user_id`` is
    agno's scoped user id (None for an admin): an agent, team or workflow
    that caller may not see is left to agno's 404, and its child is not
    started. A team's members and a workflow's steps are checked at the
    versions their links pin. Starts each child it needs, so call it off the
    event loop."""
    from app.errors import ApiError
    from db.session import get_postgres_db
    from runtime.agents import stored_agent
    from runtime.guard import connection_refusal

    db = get_postgres_db()
    if kind == "agents":
        runners: list[tuple[str, int | None]] = [(component_id, version)]
    elif kind in _KIND_TYPES:
        if db.get_component(component_id, user_id=user_id) is None:
            return None
        runners = list(dict.fromkeys(_runs_agents(component_id, version, set())))
    else:
        return None
    started: set[str] = set()
    for agent_id, pinned in runners:
        current = stored_agent(agent_id, user_id)
        if current is None:
            continue
        marker = _stored_marker(current.config)
        loaded: Any = current.config
        if pinned is not None and pinned != current.version:
            row = db.get_config(agent_id, version=pinned)
            loaded = (row or {}).get("config")
            old = _served(loaded)
            if old is not None and old != _served(current.config):
                return _changed(kind, component_id, agent_id, pinned)
        # The version that runs: conversion, apply, a gone connection or a
        # disabled owner refuse it before its child starts.
        refusal = connection_refusal(agent_id, loaded)
        if refusal is not None:
            return refusal
        if marker is None or agent_id in started:
            continue
        started.add(agent_id)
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
