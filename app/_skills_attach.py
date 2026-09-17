"""Attach platform skills to DB-backed agents when they are loaded.

agno 3.0's ``Agent.from_dict`` never restores ``skills`` (the constructor call
in ``agno/agent/_storage.py`` has no ``skills=``), so every DB-backed agent —
standalone or as a team member — rehydrates with ``skills=None``. The
``dependencies`` dict does round-trip, and the manifest compiler stores the
skills an agent references there as ``dependencies.skills: [{id, name,
version}]``.

This patch wraps ``agno.agent._storage.from_dict``: ``Agent.from_dict`` calls
it through a late module-attribute lookup, so one rebinding covers every load
path (the agents router, team member rehydration, Studio). After the original
builds the agent it reads the marker and sets ``agent.skills`` to the cached
``PlatformSkills`` from ``skills.loader``. agno reads ``agent.skills`` lazily
on every run (system-prompt snippet and the ``get_skill_*`` tools), so nothing
else needs to change.

Remove once agno resolves ``skills`` in ``from_dict`` through the registry the
way it resolves ``learning`` (upstream follow-up in ixora#275).
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def _install() -> None:
    import agno.agent._storage as storage

    sentinel = "_ixora_skills_patched"
    if getattr(storage, sentinel, False):
        return

    original = storage.from_dict

    def _patched(cls: Any, data: dict[str, Any], *args: Any, **kwargs: Any) -> Any:
        agent = original(cls, data, *args, **kwargs)
        refs = ((data or {}).get("dependencies") or {}).get("skills")
        if refs and getattr(agent, "skills", None) is None:
            from skills.loader import skills_for_refs

            try:
                agent.skills = skills_for_refs(refs)
            except Exception:  # noqa: BLE001 — a bad skill must not break the load
                logger.exception(
                    "Could not attach platform skills to agent %r", data.get("name")
                )
        return agent

    storage.from_dict = _patched  # type: ignore[assignment]
    setattr(storage, sentinel, True)


_install()
