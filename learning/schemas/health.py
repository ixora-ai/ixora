"""Learning profile for the IBM i System Health agent.

Health diagnostics are entity-centric (systems, subsystems, jobs) and
usually single-turn. User-centric stores add LLM calls to the blocking
tail at run end for little signal, so we disable them. Per-system facts
(CPU counts, ASP thresholds, job-mix baselines) accrue in entity_memory,
which is AGENTIC-only in agno 2.8 — facts persist when the agent calls
its entity tools (remember_about), not via automatic extraction.

Net effect vs DEFAULT_CONFIG:
  - No ALWAYS stores (session_context is disabled here too)
  - Agentic stores run on Haiku, not the agent's primary model
"""

from __future__ import annotations

from agno.learn import LearningMode

from agents.base import get_model
from learning.factory import LearningConfig

HEALTH_LEARNING_MODEL_ID = "anthropic:claude-haiku-4-5"

HEALTH_LEARNING_CONFIG = LearningConfig(
    # Off: sysadmin role is static; short diagnostic turns don't benefit
    # from profile/session extraction.
    enable_user_profile=False,
    enable_session_context=False,
    # Keep but demote to AGENTIC: save only when the agent decides it's
    # worth persisting (explicit preference or remediation decision).
    user_memory_mode=LearningMode.AGENTIC,
    decision_log_mode=LearningMode.AGENTIC,
    # entity_memory falls back to ``mode`` (AGENTIC) — the only legal mode
    # for it in agno 2.8; per-system facts persist via the agent's entity
    # tools (remember_about).
    # Cheap model for the AGENTIC stores when they do fire.
    learning_model=get_model(HEALTH_LEARNING_MODEL_ID),
)
