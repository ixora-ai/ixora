"""Finish DB-backed agents when agno loads them: refused keys, skills, model,
toolkits, Company tools, surface, author; drop refused keys from DB-backed teams and mark them stored; run every stored
component on the OS database; and give one agent run the model it picked.

This patch wraps ``agno.agent._storage.from_dict``: ``Agent.from_dict`` calls
it through a late module-attribute lookup, so one rebinding covers every load
path (the agents router, team member rehydration, Studio, listings). A second
wraps ``agno.team._storage.from_dict`` the same way for ``Team.from_dict``
(the teams router, nested teams, workflow steps).

Before the original runs:

- **Refused keys.** A copy of the config without the keys of
  :data:`runtime.agents.REFUSED_CONFIG_KEYS` (``filesystem`` among them) goes
  to agno, with a warning naming the component, for agents and teams alike.
  The write routes refuse those keys (``app.manifest.guard``,
  ``app.manifest.compile``); this covers a row stored before the refusal, or
  by any other path. The caller's dict is never changed.
- **Model.** The config's model is replaced by the live model it runs with
  (:func:`runtime.models.stored_model`), and agno keeps a model instance as
  it is. A manifest agent runs the model D8 resolves — override, else its
  manifest's preference when the catalog holds it, else the instance
  default — not the one frozen into its config at apply time; the first of
  those that builds wins. Another stored config whose model names a model
  provider, an ``IXORA_ENDPOINTS`` name, or a name agno does not know is built
  through ixora's resolver, so it gets its URL and key without agno's
  registry; other agno providers stay with agno.

After the original builds the agent:

- **Skills.** agno 3.0's ``Agent.from_dict`` never restores ``skills`` (the
  constructor call in ``agno/agent/_storage.py`` has no ``skills=``), so every
  DB-backed agent rehydrates with ``skills=None``. The ``dependencies`` dict
  does round-trip, and the manifest compiler stores the skills an agent
  references there as ``dependencies.skills: [{id, name, version}]``; the
  patch sets ``agent.skills`` to the cached ``PlatformSkills`` from
  ``skills.loader``. agno reads ``agent.skills`` lazily on every run
  (system-prompt snippet and the ``get_skill_*`` tools). Remove once agno
  resolves ``skills`` in ``from_dict`` through the registry the way it
  resolves ``learning`` (upstream follow-up in ixora#275).
- **Toolkits.** A manifest agent's ``dependencies.toolkits`` marker names the
  stored toolkits (external MCP servers) it uses; each instance toolkit, and
  each personal one of the version's applier while they are enabled, is
  appended to ``agent.tools`` as a fresh ``IxoraMCPTools``
  (``builtin:web``: the web provider's tools; ``builtin:slack``: agno's
  ``SlackTools``, while ``SLACK_TOKEN`` is set). agno connects them when a run
  starts and closes them when it ends (:mod:`toolkits.runtime`). Only
  manifest-managed configs are read: apply alone writes the marker, and the
  definition guard refuses a forged ``metadata.ixora``. The agent id comes
  from the config (the compiler writes it), because agno sets ``agent.id``
  only after ``from_dict`` returns.
- **Company.** While ``IXORA_COMPANY`` is on, a manifest agent gets a fresh
  :class:`app.company_tools.IxoraCompanyTools` appended to ``agent.tools``
  (read Products, Projects and Tasks; propose a Project or Task), unless its
  ``dependencies.company`` is ``false`` (the manifest's ``company: false``).
  Only manifest-managed configs get it here; pack agents get theirs at boot
  (``app.factory``), and Ixora Assistant and Mini Agent never load through
  here. It makes no IBM i call, so it is
  not part of the surface: the surface is taken from the stored config before
  anything is attached.
- **Surface.** ``dependencies[runtime.agents.SURFACE_KEY]`` is set to the
  surface of the config the agent was built from, replacing any value the
  config carries. A tool call runs on a binding only when this matches the
  surface the binding's owner consented to (:mod:`runtime.resolve`).
  ``dependencies`` survives agno's ``deep_copy``; the caller's run
  ``dependencies`` never reach the agent object.
- **Author.** ``dependencies[runtime.agents.AUTHOR_KEY]`` is set to the
  config's ``metadata.ixora.applied_by`` (the principal who applied that
  version), or removed when it has none. Coverage (whose default connection
  may run the agent) reads it here, not from ``agent.metadata``: agno merges
  the session's metadata into that on every run.
- **Stored team.** A team gets ``dependencies[runtime.agents.STORED_TEAM_KEY]``
  set to ``True``, replacing any value the config carries: its leader's tools
  follow the instance default approval mode (``app._approval_mode``).

A failure in the skills, toolkits, Company, or model step is logged and never
breaks the load.

**The OS database.** ``agno.agent._storage``, ``agno.team._storage`` and
``agno.workflow.workflow`` each look up ``resolve_db_from_config`` by name at
call time; it is rebound in all three to :func:`_os_db`, so every stored agent,
team and workflow (and every member or step loaded through them) runs on the OS
database. agno's own resolver would build a ``db`` the config names with its
own ``db_url``, ``db_file`` or table names as a fresh engine, unmasked by
``db.redacted``. A ``db`` that differs from the OS database logs a warning; the
definition guard refuses one on write.

**Per-run model.** A third patch wraps the ``resolve_agent`` the agents
router calls. It returns a copy of the agent built for the request (a
``deep_copy`` of a code-defined agent, or a fresh load of a stored one). When
the run guard set :data:`runtime.models.run_model` for this agent, the copy
runs that model. The shared and stored agents keep theirs; so does the copy's
memory manager, which ``deep_copy`` shares with the shared agent.
"""

from __future__ import annotations

import functools
import logging
from typing import Any

logger = logging.getLogger(__name__)


def _attach_skills(agent: Any, data: dict[str, Any]) -> None:
    refs = ((data or {}).get("dependencies") or {}).get("skills")
    if not refs or getattr(agent, "skills", None) is not None:
        return
    from skills.loader import skills_for_refs

    try:
        agent.skills = skills_for_refs(refs)
    except Exception:  # noqa: BLE001 — a bad skill must not break the load
        logger.exception(
            "Could not attach platform skills to agent %r", data.get("name")
        )


def _attach_toolkits(agent: Any, data: dict[str, Any]) -> None:
    from runtime.agents import is_manifest_managed, ixora_metadata

    refs = ((data or {}).get("dependencies") or {}).get("toolkits")
    if not refs or not is_manifest_managed((data or {}).get("metadata")):
        return
    try:
        if agent.tools is not None and not isinstance(agent.tools, list):
            raise TypeError("the agent's tools are not a list")
        from toolkits.runtime import toolkits_for_refs

        applied_by = ixora_metadata(data).get("applied_by")
        agent.tools = [
            *(agent.tools or []),
            *toolkits_for_refs(
                refs,
                applied_by=applied_by if isinstance(applied_by, str) else None,
                agent_id=data.get("id") or getattr(agent, "id", None),
            ),
        ]
    except Exception:  # noqa: BLE001 — a bad toolkit must not break the load
        logger.exception("Could not attach toolkits to agent %r", data.get("name"))


def _attach_company(agent: Any, data: dict[str, Any]) -> None:
    from config import settings
    from runtime.agents import is_manifest_managed

    dependencies = (data or {}).get("dependencies") or {}
    if (
        not settings.features.company
        or dependencies.get("company") is False
        or not is_manifest_managed((data or {}).get("metadata"))
    ):
        return
    try:
        if agent.tools is not None and not isinstance(agent.tools, list):
            raise TypeError("the agent's tools are not a list")
        from app.company_tools import IxoraCompanyTools

        agent.tools = [*(agent.tools or []), IxoraCompanyTools()]
    except Exception:  # noqa: BLE001 — a bad toolkit must not break the load
        logger.exception("Could not attach Company tools to agent %r", data.get("name"))


def _without_refused(kind: str, data: dict[str, Any]) -> dict[str, Any]:
    """A copy of ``data`` without the keys no stored component carries."""
    from runtime.agents import REFUSED_CONFIG_KEYS

    refused = [key for key in REFUSED_CONFIG_KEYS if key in data]
    if refused:
        logger.warning(
            "Stored %s %r sets refused keys (%s); it loads without them.",
            kind,
            data.get("id") or data.get("name"),
            ", ".join(refused),
        )
    return {key: value for key, value in data.items() if key not in refused}


def _os_db(db_data: dict[str, Any], registry: Any = None) -> Any:
    """agno's ``resolve_db_from_config`` for ixora: the OS database, whatever
    the stored ``db`` names."""
    from db.session import get_postgres_db
    from runtime.agents import db_divergence

    if differing := db_divergence(db_data):
        logger.warning(
            "A stored component's db differs from the OS database (%s); "
            "it runs on the OS database.",
            ", ".join(differing),
        )
    return get_postgres_db()


def _with_live_model(data: dict[str, Any]) -> dict[str, Any]:
    """``data`` with its model replaced by the live model it runs with, or
    ``data`` itself when agno keeps the stored model or the build fails."""
    from runtime.models import stored_model

    try:
        model = stored_model(data or {})
    except Exception:  # noqa: BLE001 — keep the stored model rather than fail
        logger.exception("Could not resolve the model of agent %r", data.get("name"))
        return data
    return data if model is None else {**data, "model": model}


def _install() -> None:
    import agno.agent._storage as storage

    sentinel = "_ixora_load_patched"
    if getattr(storage, sentinel, False):
        return

    original = storage.from_dict

    @functools.wraps(original)
    def _patched(cls: Any, data: dict[str, Any], *args: Any, **kwargs: Any) -> Any:
        from runtime.agents import (
            AUTHOR_KEY,
            SURFACE_KEY,
            definition_surface,
            ixora_metadata,
        )

        surface = definition_surface(data or {})
        author = ixora_metadata(data or {}).get("applied_by")
        config = _with_live_model(_without_refused("agent", data))
        agent = original(cls, config, *args, **kwargs)
        _attach_skills(agent, data)
        _attach_toolkits(agent, data)
        _attach_company(agent, data)
        dependencies = {
            key: value
            for key, value in (
                agent.dependencies if isinstance(agent.dependencies, dict) else {}
            ).items()
            if key != AUTHOR_KEY
        }
        dependencies[SURFACE_KEY] = surface
        if isinstance(author, str):
            dependencies[AUTHOR_KEY] = author
        agent.dependencies = dependencies
        return agent

    storage.from_dict = _patched  # type: ignore[assignment]
    setattr(storage, sentinel, True)


def _install_team() -> None:
    import agno.team._storage as storage

    sentinel = "_ixora_team_load_patched"
    if getattr(storage, sentinel, False):
        return

    original = storage.from_dict

    @functools.wraps(original)
    def _patched(cls: Any, data: dict[str, Any], *args: Any, **kwargs: Any) -> Any:
        from runtime.agents import STORED_TEAM_KEY

        team = original(cls, _without_refused("team", data), *args, **kwargs)
        dependencies = team.dependencies if isinstance(team.dependencies, dict) else {}
        team.dependencies = {**dependencies, STORED_TEAM_KEY: True}
        return team

    storage.from_dict = _patched  # type: ignore[assignment]
    setattr(storage, sentinel, True)


def _install_db() -> None:
    import agno.agent._storage as agent_storage
    import agno.team._storage as team_storage
    import agno.workflow.workflow as workflow_module

    for module in (agent_storage, team_storage, workflow_module):
        module.resolve_db_from_config = _os_db  # type: ignore[attr-defined]


def _install_run_model() -> None:
    import agno.os.routers.agents.router as agents_router
    from agno.agent import Agent

    sentinel = "_ixora_run_model_patched"
    if getattr(agents_router, sentinel, False):
        return

    original = agents_router.resolve_agent

    async def _patched(agent_id: str, *args: Any, **kwargs: Any) -> Any:
        from runtime.models import run_model

        agent = await original(agent_id, *args, **kwargs)
        chosen = run_model.get()
        if chosen is not None and chosen[0] == agent_id and isinstance(agent, Agent):
            agent.model = chosen[1]
        return agent

    agents_router.resolve_agent = _patched  # type: ignore[assignment]
    setattr(agents_router, sentinel, True)


_install()
_install_team()
_install_db()
_install_run_model()
