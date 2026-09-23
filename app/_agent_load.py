"""Finish DB-backed agents when agno loads them: skills, model, surface, author.

This patch wraps ``agno.agent._storage.from_dict``: ``Agent.from_dict`` calls
it through a late module-attribute lookup, so one rebinding covers every load
path (the agents router, team member rehydration, Studio, listings). After the
original builds the agent:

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
- **Model.** A manifest agent runs the model D8 resolves — override, else its
  manifest's preference when the catalog holds it, else the instance default
  (:func:`runtime.models.stored_model_id`) — not the one frozen into its
  config at apply time.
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

A failure in the skills or model step is logged and never breaks the load.
"""

from __future__ import annotations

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


def _wire_model(agent: Any, data: dict[str, Any]) -> None:
    from runtime.models import build_model, stored_model_id

    try:
        model_id = stored_model_id(data or {})
        if model_id is not None:
            agent.model = build_model(model_id)
    except Exception:  # noqa: BLE001 — keep the stored model rather than fail
        logger.exception("Could not resolve the model of agent %r", data.get("name"))


def _install() -> None:
    import agno.agent._storage as storage

    sentinel = "_ixora_load_patched"
    if getattr(storage, sentinel, False):
        return

    original = storage.from_dict

    def _patched(cls: Any, data: dict[str, Any], *args: Any, **kwargs: Any) -> Any:
        from runtime.agents import (
            AUTHOR_KEY,
            SURFACE_KEY,
            definition_surface,
            ixora_metadata,
        )

        surface = definition_surface(data or {})
        author = ixora_metadata(data or {}).get("applied_by")
        agent = original(cls, data, *args, **kwargs)
        _attach_skills(agent, data)
        _wire_model(agent, data)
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


_install()
