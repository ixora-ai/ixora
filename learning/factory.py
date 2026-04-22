"""
Factory for the IBM i LearningMachine.

One configuration, one factory, one call site per agent. Scale extension
points live in this file:
  - LearningConfig fields       — custom schemas, per-store modes, extra
                                  instructions
  - DEFAULT_CONFIG              — shared default used by every agent/team
  - resolve_namespace()         — scoping strategy (phase 2: system-id)

Adding a custom schema or changing namespace strategy never requires
touching agent code.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from agno.learn import (
    DecisionLogConfig,
    EntityMemoryConfig,
    LearnedKnowledgeConfig,
    LearningMachine,
    LearningMode,
    SessionContextConfig,
    UserMemoryConfig,
    UserProfileConfig,
)

from db.session import get_postgres_db
from learning.knowledge import ibmi_knowledge

_DEFAULT_LEARNING_MODEL_RESOLVED: bool = False
_DEFAULT_LEARNING_MODEL: Any = None


def _default_learning_model() -> Any:
    """Resolve ``IXORA_LEARNING_MODEL`` once, or None when unset."""

    global _DEFAULT_LEARNING_MODEL_RESOLVED, _DEFAULT_LEARNING_MODEL
    if _DEFAULT_LEARNING_MODEL_RESOLVED:
        return _DEFAULT_LEARNING_MODEL
    from agents.config import DEFAULT_LEARNING_MODEL_ID

    if DEFAULT_LEARNING_MODEL_ID:
        from agents.base import get_model

        _DEFAULT_LEARNING_MODEL = get_model(DEFAULT_LEARNING_MODEL_ID)
    _DEFAULT_LEARNING_MODEL_RESOLVED = True
    return _DEFAULT_LEARNING_MODEL


@dataclass(frozen=True)
class LearningConfig:
    """Declarative config for the IBM i LearningMachine.

    Change a field here to change behavior for every agent + team.
    Per-agent specialization is possible via ``get_learning(config=...)``
    but should be rare.
    """

    mode: LearningMode = LearningMode.AGENTIC

    # Schemas — None means "use Agno's generic shape". Add an IBM i-specific
    # dataclass here when extraction quality on a store needs improvement.
    user_profile_schema: type | None = None
    user_memory_schema: type | None = None
    entity_memory_schema: type | None = None
    session_context_schema: type | None = None

    # Per-store mode override
    user_profile_mode: LearningMode | None = None
    user_memory_mode: LearningMode | None = None
    entity_memory_mode: LearningMode | None = None
    session_context_mode: LearningMode | None = None
    decision_log_mode: LearningMode | None = None
    learned_knowledge_mode: LearningMode | None = LearningMode.AGENTIC

    # Per-store enable flags. Disabled stores don't register on the
    # LearningMachine, so they never fire an extraction LLM call and
    # don't add to the blocking tail at run end.
    enable_user_profile: bool = True
    enable_user_memory: bool = True
    enable_session_context: bool = True
    enable_entity_memory: bool = True
    enable_learned_knowledge: bool = True
    enable_decision_log: bool = True

    # Model used by every enabled store for extraction. When None each
    # store falls back to Agno's default (typically the agent's model).
    # Set this to a Haiku instance to cut the critical-path extraction
    # cost without touching the agent's primary model.
    learning_model: Any = None

    # Optional per-store additional_instructions; keyed by store name:
    #   "user_profile" | "user_memory" | "session_context" |
    #   "entity_memory" | "learned_knowledge" | "decision_log"
    extra_instructions: Mapping[str, str] = field(default_factory=dict)


DEFAULT_CONFIG = LearningConfig(
    # IBM i conversations are multi-turn troubleshooting flows, not one-off
    # Q&A. Keep entity_memory + session_context on the hot path so the
    # agent accumulates per-system facts and carries narrative across
    # turns. Every other store runs AGENTIC (via ``mode`` fallback) so
    # the blocking tail stays at two Haiku calls.
    entity_memory_mode=LearningMode.ALWAYS,
    session_context_mode=LearningMode.ALWAYS,
)


def resolve_namespace() -> str:
    """Single resolution point for scoping strategy.

    Phase 1: hardcoded "ibmi" — all agents share one namespace, so
    cross-domain recall (security ↔ health ↔ perf) is automatic.
    Phase 2: read auth contextvar (auth/context.py::mcp_connection_id)
    and return ``f"system:{connection_id}"`` when multi-system ships.
    """
    return "ibmi"


def get_learning(config: LearningConfig = DEFAULT_CONFIG) -> LearningMachine:
    """Return the shared IBM i LearningMachine.

    Every agent and team should call this with no arguments. Pass a
    custom ``config`` only when a specific agent genuinely needs a
    different learning profile.

    Disabled stores are emitted as ``False`` to LearningMachine so they
    are never initialized and never run an extraction LLM call. When
    ``config.learning_model`` is set, it overrides the per-store model
    for every enabled store; otherwise the extraction model resolves
    lazily from ``IXORA_LEARNING_MODEL`` / ``agent_models.yaml`` via
    ``_default_learning_model()``.
    """
    ns = resolve_namespace()
    ei = config.extra_instructions
    model = config.learning_model or _default_learning_model()

    user_profile: Any = False
    if config.enable_user_profile:
        user_profile = UserProfileConfig(
            mode=config.user_profile_mode or config.mode,
            schema=config.user_profile_schema,
            additional_instructions=ei.get("user_profile"),
            model=model,
        )

    user_memory: Any = False
    if config.enable_user_memory:
        user_memory = UserMemoryConfig(
            mode=config.user_memory_mode or config.mode,
            schema=config.user_memory_schema,
            additional_instructions=ei.get("user_memory"),
            model=model,
        )

    session_context: Any = False
    if config.enable_session_context:
        session_context = SessionContextConfig(
            mode=config.session_context_mode or config.mode,
            schema=config.session_context_schema,
            additional_instructions=ei.get("session_context"),
            model=model,
        )

    entity_memory: Any = False
    if config.enable_entity_memory:
        entity_memory = EntityMemoryConfig(
            mode=config.entity_memory_mode or config.mode,
            schema=config.entity_memory_schema,
            namespace=ns,
            additional_instructions=ei.get("entity_memory"),
            model=model,
        )

    learned_knowledge: Any = False
    if config.enable_learned_knowledge:
        learned_knowledge = LearnedKnowledgeConfig(
            mode=config.learned_knowledge_mode or config.mode,
            namespace=ns,
            additional_instructions=ei.get("learned_knowledge"),
            model=model,
        )

    decision_log: Any = False
    if config.enable_decision_log:
        decision_log = DecisionLogConfig(
            mode=config.decision_log_mode or config.mode,
            additional_instructions=ei.get("decision_log"),
            model=model,
        )

    return LearningMachine(
        db=get_postgres_db(),
        knowledge=ibmi_knowledge if config.enable_learned_knowledge else None,
        namespace=ns,
        user_profile=user_profile,
        user_memory=user_memory,
        session_context=session_context,
        entity_memory=entity_memory,
        learned_knowledge=learned_knowledge,
        decision_log=decision_log,
    )
