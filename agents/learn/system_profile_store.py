"""
IBM i System Profile Store
===========================

Custom LearningStore that maintains a structured profile of the IBM i system.
The profile captures system identity (OS version, serial number, LPAR info),
key libraries, subsystems, system values, and timestamped observations.

Mode: AGENTIC only — the team leader explicitly calls tools when it discovers
system facts. No auto-extraction (no LLM calls in process()).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Union

from agno.utils.log import log_debug, log_warning

try:
    from agno.db.base import AsyncBaseDb, BaseDb
except ImportError:
    pass

PROFILE_ID = "ibmi_system_profile"
LEARNING_TYPE = "ibmi_system_profile"


@dataclass
class IBMiSystemProfile:
    """Structured profile of an IBM i system."""

    system_name: Optional[str] = None
    os_version: Optional[str] = None
    partition_id: Optional[str] = None
    serial_number: Optional[str] = None
    security_level: Optional[int] = None
    libraries: Dict[str, str] = field(default_factory=dict)
    subsystems: Dict[str, str] = field(default_factory=dict)
    system_values: Dict[str, str] = field(default_factory=dict)
    notes: List[Dict[str, str]] = field(default_factory=list)
    updated_at: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> IBMiSystemProfile:
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


@dataclass
class IBMiSystemProfileStore:
    """Custom LearningStore for IBM i system profile.

    Stores a single structured profile describing the IBM i system.
    Tools: update_system_profile, record_system_detail, add_system_note.
    """

    db: Optional[Union["BaseDb", "AsyncBaseDb"]] = None
    debug_mode: bool = False
    _updated: bool = field(default=False, init=False)

    # --- LearningStore protocol ---

    @property
    def learning_type(self) -> str:
        return LEARNING_TYPE

    @property
    def schema(self) -> Any:
        return IBMiSystemProfile

    def recall(self, **kwargs: Any) -> Optional[IBMiSystemProfile]:
        return self._load()

    async def arecall(self, **kwargs: Any) -> Optional[IBMiSystemProfile]:
        return self._load()

    def process(self, messages: List[Any], **kwargs: Any) -> None:
        pass

    async def aprocess(self, messages: List[Any], **kwargs: Any) -> None:
        pass

    def build_context(self, data: Any) -> str:
        if not data:
            return (
                "<ibmi_system_profile>\n"
                "No system profile recorded yet. Use tools to record system facts "
                "as you discover them.\n"
                "</ibmi_system_profile>"
            )
        profile: IBMiSystemProfile = data
        parts: list[str] = ["<ibmi_system_profile>"]

        if profile.system_name:
            parts.append(f"System Name: {profile.system_name}")
        if profile.os_version:
            parts.append(f"OS Version: {profile.os_version}")
        if profile.partition_id:
            parts.append(f"Partition ID: {profile.partition_id}")
        if profile.serial_number:
            parts.append(f"Serial Number: {profile.serial_number}")
        if profile.security_level is not None:
            parts.append(f"Security Level: {profile.security_level}")

        if profile.libraries:
            parts.append("\nKey Libraries:")
            for name, purpose in profile.libraries.items():
                parts.append(f"  {name}: {purpose}")

        if profile.subsystems:
            parts.append("\nSubsystems:")
            for name, desc in profile.subsystems.items():
                parts.append(f"  {name}: {desc}")

        if profile.system_values:
            parts.append("\nSystem Values:")
            for sysval, value in profile.system_values.items():
                parts.append(f"  {sysval} = {value}")

        if profile.notes:
            parts.append(f"\nRecent Notes ({len(profile.notes)}):")
            for note in profile.notes[-5:]:
                parts.append(
                    f"  [{note.get('timestamp', '?')}] {note.get('category', '?')}: {note.get('content', '')}"
                )

        if profile.updated_at:
            parts.append(f"\nLast Updated: {profile.updated_at}")

        parts.append("</ibmi_system_profile>")
        return "\n".join(parts)

    def get_tools(self, **kwargs: Any) -> List[Callable]:
        return self._build_tools()

    async def aget_tools(self, **kwargs: Any) -> List[Callable]:
        return self._build_tools()

    @property
    def was_updated(self) -> bool:
        return self._updated

    # --- Internal ---

    def _load(self) -> Optional[IBMiSystemProfile]:
        if not self.db:
            return None
        try:
            result: Optional[Dict[str, Any]] = self.db.get_learning(  # type: ignore[assignment, union-attr]
                learning_type=LEARNING_TYPE
            )
            if result and result.get("content"):
                return IBMiSystemProfile.from_dict(result["content"])
            return None
        except Exception as e:
            log_debug(f"IBMiSystemProfileStore._load failed: {e}")
            return None

    def _save(self, profile: IBMiSystemProfile) -> None:
        if not self.db:
            return
        try:
            profile.updated_at = datetime.now(timezone.utc).isoformat()
            self.db.upsert_learning(  # type: ignore[union-attr]
                id=PROFILE_ID,
                learning_type=LEARNING_TYPE,
                content=profile.to_dict(),
            )
            self._updated = True
            log_debug("IBMiSystemProfileStore: saved profile")
        except Exception as e:
            log_warning(f"IBMiSystemProfileStore._save failed: {e}")

    def _get_or_create(self) -> IBMiSystemProfile:
        return self._load() or IBMiSystemProfile()

    def _build_tools(self) -> list[Callable]:
        store = self

        def update_system_profile(field: str, value: str) -> str:
            """Update a top-level system profile field.

            Use this when you discover system identity facts like the system name,
            OS version, partition ID, serial number, or security level.

            Args:
                field: Field name — one of: system_name, os_version, partition_id,
                       serial_number, security_level
                value: The value to set.

            Returns:
                Confirmation of the update.
            """
            allowed = {
                "system_name",
                "os_version",
                "partition_id",
                "serial_number",
                "security_level",
            }
            if field not in allowed:
                return f"Invalid field '{field}'. Must be one of: {', '.join(sorted(allowed))}"
            profile = store._get_or_create()
            coerced: Any = value
            if field == "security_level":
                try:
                    coerced = int(value)
                except ValueError:
                    return f"security_level must be an integer, got '{value}'"
            setattr(profile, field, coerced)
            store._save(profile)
            return f"System profile updated: {field} = {coerced}"

        def record_system_detail(category: str, key: str, value: str) -> str:
            """Record a detail about the IBM i system in a category dictionary.

            Categories: libraries (name->purpose), subsystems (name->description),
            system_values (sysval->value).

            Args:
                category: One of: libraries, subsystems, system_values
                key: The key within the category (e.g. library name, sysval name).
                value: Description or value.

            Returns:
                Confirmation of the update.
            """
            allowed = {"libraries", "subsystems", "system_values"}
            if category not in allowed:
                return f"Invalid category '{category}'. Must be one of: {', '.join(sorted(allowed))}"
            profile = store._get_or_create()
            getattr(profile, category)[key] = value
            store._save(profile)
            return f"Recorded {category}: {key} = {value}"

        def add_system_note(category: str, content: str) -> str:
            """Add a timestamped observation about the IBM i system.

            Use this to record notable findings, anomalies, or configuration
            observations discovered during analysis.

            Args:
                category: Note category (e.g. 'performance', 'security', 'config', 'ptf').
                content: The observation text.

            Returns:
                Confirmation that the note was added.
            """
            profile = store._get_or_create()
            profile.notes.append(
                {
                    "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
                    "category": category,
                    "content": content,
                }
            )
            if len(profile.notes) > 50:
                profile.notes = profile.notes[-50:]
            store._save(profile)
            return f"System note added [{category}]: {content[:80]}"

        return [update_system_profile, record_system_detail, add_system_note]
