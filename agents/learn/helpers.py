"""
Learning Machine Factories
===========================

Wire up LearningMachine instances for agents and the team.

- get_agent_learning(domain) — standalone agents, domain-namespaced
- get_team_learning()        — ibmi_team, full learning suite + SystemProfile
"""

from agno.learn import (
    DecisionLogConfig,
    EntityMemoryConfig,
    LearnedKnowledgeConfig,
    LearningMachine,
    LearningMode,
    SessionContextConfig,
    UserMemoryConfig,
)

from agents.learn.global_search_store import GlobalSearchStore
from agents.learn.knowledge import ibmi_knowledge
from agents.learn.namespaces import Namespace
from agents.learn.system_profile_store import IBMiSystemProfileStore
from db.session import get_postgres_db


def get_agent_learning(domain: str) -> LearningMachine:
    """For standalone main agents — domain-namespaced LearnedKnowledge.

    Agent saves insights tagged with its domain namespace.
    Agent searches only within its domain via ``search_learnings``.
    Agent can search ALL domains via ``search_all_learnings`` (read-only).
    """
    return LearningMachine(
        knowledge=ibmi_knowledge,
        learned_knowledge=LearnedKnowledgeConfig(
            mode=LearningMode.AGENTIC,
            namespace=domain,
        ),
        namespace=domain,
        custom_stores={
            "global_search": GlobalSearchStore(knowledge=ibmi_knowledge),
        },
    )


def get_team_learning() -> LearningMachine:
    """For ibmi_team — full learning suite + custom SystemProfile.

    Team uses namespace="global" for LearnedKnowledge -> cross-domain search.
    EntityMemory auto-extracts IBM i objects from every conversation.
    DecisionLog records actions/recommendations for audit.
    SessionContext tracks investigation state.
    """
    db = get_postgres_db()
    return LearningMachine(
        knowledge=ibmi_knowledge,
        entity_memory=EntityMemoryConfig(
            mode=LearningMode.ALWAYS,
            namespace="ibmi:system",
        ),
        learned_knowledge=LearnedKnowledgeConfig(
            mode=LearningMode.AGENTIC,
            namespace=Namespace.GLOBAL,
        ),
        decision_log=DecisionLogConfig(mode=LearningMode.AGENTIC),
        session_context=SessionContextConfig(),
        user_memory=UserMemoryConfig(mode=LearningMode.AGENTIC),
        custom_stores={
            "system_profile": IBMiSystemProfileStore(db=db),
        },
    )
