"""Learning profile for the IBM i System Health agent.

Health diagnostics are entity-centric (systems, subsystems, jobs) and
usually single-turn. User-centric stores add LLM calls to the blocking
tail at run end for little signal, so we disable them. The one store
worth keeping on the hot path is entity_memory — that's where per-system
facts (CPU counts, ASP thresholds, job-mix baselines) accrue.

Net effect vs DEFAULT_CONFIG:
  - 4 ALWAYS stores -> 1 ALWAYS store (entity_memory)
  - Extraction runs on Haiku, not the agent's primary model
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
    # Keep entity_memory on the hot path. Must be explicit: without it the
    # store falls back to ``mode`` (AGENTIC) and per-system facts never
    # persist automatically.
    entity_memory_mode=LearningMode.ALWAYS,
    # Cheap model for the one remaining ALWAYS store (entity_memory)
    # and the two AGENTIC stores above when they do fire.
    learning_model=get_model(HEALTH_LEARNING_MODEL_ID),
)
