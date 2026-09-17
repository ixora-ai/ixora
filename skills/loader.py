"""Attach stored platform skills to an agent at load time.

agno's ``Skills`` reads every skill from a folder on disk (``source_path``) and
``Agent.from_dict`` never restores ``skills``, so a DB-backed agent needs two
things this module provides:

- :class:`StoredSkills`, a ``SkillLoader`` that materializes ``ixora_skills``
  rows into a RAM-backed cache folder (one per row id, written once) so agno's
  own ``get_skill_reference`` / ``get_skill_script`` path checks keep working;
- :class:`PlatformSkills`, a ``Skills`` whose script tool refuses
  ``execute=True`` — uploaded code is readable, never run in ``agentos-api``.

:func:`skills_for_refs` turns the ``dependencies.skills`` marker a compiled
config carries (``[{"id", "name", "version"}]``) into one cached
``PlatformSkills`` per distinct id tuple; ``app/_skills_attach.py`` calls it
from the ``from_dict`` seam.
"""

from __future__ import annotations

import json
import logging
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any

from agno.skills import Skill, Skills
from agno.skills.loaders.base import SkillLoader

from skills.store import SkillRecord

logger = logging.getLogger(__name__)

_SHM_DIR = Path("/dev/shm")
# RAM-backed on Linux/containers, OS temp dir elsewhere — same rule as the
# ``ibmi`` CLI tool YAML in ``agents/config.py``.
SKILLS_RAMDIR = (
    _SHM_DIR / "ixora-skills"
    if _SHM_DIR.is_dir()
    else Path(tempfile.gettempdir()) / "ixora-skills"
)
_MATERIALIZED_MARKER = ".materialized"


def materialize(record: SkillRecord, cache_dir: Path = SKILLS_RAMDIR) -> Path:
    """Write ``record``'s files under ``cache_dir/<id>`` once; return the folder."""
    folder = cache_dir / record.id
    if (folder / _MATERIALIZED_MARKER).is_file():
        return folder
    folder.mkdir(parents=True, exist_ok=True)
    for rel, content in record.files.items():
        target = folder / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    (folder / _MATERIALIZED_MARKER).write_text(record.content_hash)
    return folder


class StoredSkills(SkillLoader):
    """``SkillLoader`` over store records; the folder exists only for agno's path checks."""

    def __init__(
        self, records: list[SkillRecord], cache_dir: Path = SKILLS_RAMDIR
    ) -> None:
        self.records = records
        self.cache_dir = cache_dir

    def load(self) -> list[Skill]:
        skills: list[Skill] = []
        for record in self.records:
            folder = materialize(record, self.cache_dir)
            fm = record.frontmatter
            skills.append(
                Skill(
                    name=record.name,
                    description=record.description,
                    instructions=record.instructions,
                    source_path=str(folder),
                    scripts=record.scripts,
                    references=record.references,
                    metadata=fm.get("metadata"),
                    license=fm.get("license"),
                    compatibility=fm.get("compatibility"),
                    allowed_tools=fm.get("allowed-tools"),
                )
            )
        return skills


class PlatformSkills(Skills):
    """``Skills`` for stored bundles: scripts can be read, never executed (v1)."""

    def _get_skill_script(
        self,
        skill_name: str,
        script_path: str | None = None,
        execute: bool = False,
        args: list[str] | None = None,
        timeout: int = 30,
    ) -> str:
        """Read a script from a skill. Execution is disabled for platform skills.

        Args:
            skill_name: The name of the skill.
            script_path: The filename of the script.
            execute: Must be False — platform skills are read-only.
            args: Ignored.
            timeout: Ignored.

        Returns:
            A JSON string with the script content, or an error.
        """
        if execute:
            return json.dumps(
                {
                    "error": (
                        "Script execution is disabled for platform skills; "
                        "read it with execute=False and follow it with the "
                        "agent's own tools."
                    ),
                    "skill_name": skill_name,
                    "script_path": script_path,
                }
            )
        return super()._get_skill_script(
            skill_name, script_path, execute=False, args=args, timeout=timeout
        )


@lru_cache(maxsize=256)
def _skills_for_ids(ids: tuple[str, ...]) -> PlatformSkills | None:
    from skills.router import get_skills_store

    store = get_skills_store()
    records: list[SkillRecord] = []
    for skill_id in ids:
        record = store.get_by_id(skill_id)
        if record is None:
            logger.warning(
                "Stored skill %s no longer exists; the agent runs without it", skill_id
            )
            continue
        records.append(record)
    if not records:
        return None
    return PlatformSkills(loaders=[StoredSkills(records)])


def skills_for_refs(refs: Any) -> Skills | None:
    """``dependencies.skills`` marker → a cached ``Skills`` (``None`` if empty)."""
    if not isinstance(refs, list):
        return None
    ids = tuple(
        str(ref["id"]) for ref in refs if isinstance(ref, dict) and ref.get("id")
    )
    if not ids:
        return None
    return _skills_for_ids(ids)


def clear_cache() -> None:
    """Forget every cached ``Skills`` (tests, and after a store change)."""
    _skills_for_ids.cache_clear()
