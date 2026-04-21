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


@dataclass(frozen=True)
class LearningConfig:
    """Declarative config for the IBM i LearningMachine.

    Change a field here to change behavior for every agent + team.
    Per-agent specialization is possible via ``get_learning(config=...)``
    but should be rare.
    """

    mode: LearningMode = LearningMode.ALWAYS

    # Schemas — None means "use Agno's generic shape". Add an IBM i-specific
    # dataclass here when extraction quality on a store needs improvement.
    user_profile_schema: type | None = None
    user_memory_schema: type | None = None
    entity_memory_schema: type | None = None
    session_context_schema: type | None = None

    # Per-store mode override (None -> inherit .mode). Useful if, e.g.,
    # LearnedKnowledge should be PROPOSE for a sensitive agent.
    learned_knowledge_mode: LearningMode | None = None

    # Optional per-store additional_instructions; keyed by store name:
    #   "user_profile" | "user_memory" | "session_context" |
    #   "entity_memory" | "learned_knowledge" | "decision_log"
    extra_instructions: Mapping[str, str] = field(default_factory=dict)


DEFAULT_CONFIG = LearningConfig()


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
    """
    ns = resolve_namespace()
    ei = config.extra_instructions
    return LearningMachine(
        db=get_postgres_db(),
        knowledge=ibmi_knowledge,
        namespace=ns,
        user_profile=UserProfileConfig(
            mode=config.mode,
            schema=config.user_profile_schema,
            additional_instructions=ei.get("user_profile"),
        ),
        user_memory=UserMemoryConfig(
            mode=config.mode,
            schema=config.user_memory_schema,
            additional_instructions=ei.get("user_memory"),
        ),
        session_context=SessionContextConfig(
            mode=config.mode,
            schema=config.session_context_schema,
            additional_instructions=ei.get("session_context"),
        ),
        entity_memory=EntityMemoryConfig(
            mode=config.mode,
            schema=config.entity_memory_schema,
            namespace=ns,
            additional_instructions=ei.get("entity_memory"),
        ),
        learned_knowledge=LearnedKnowledgeConfig(
            mode=config.learned_knowledge_mode or config.mode,
            namespace=ns,
            additional_instructions=ei.get("learned_knowledge"),
        ),
        decision_log=DecisionLogConfig(
            mode=config.mode,
            additional_instructions=ei.get("decision_log"),
        ),
    )
