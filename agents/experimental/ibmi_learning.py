"""IBM i Learning Agent (experimental).

Expo-floor agent that does double duty: teaches IBM i basics, runs SQL,
and absorbs "hidden gems / gotchas / fun facts" contributed by visitors so
the corpus persists across booths/sessions for the next visitor.

Combines the SQL service discovery toolsets (sql_service_guide pattern)
with the full Db2 SQL suite (text2sql pattern) plus the Parallel.ai
``query_web`` research sub-agent, and configures Agno's followup channel
on Haiku so the agent can ask one clarifying question per gem before
persisting it via ``save_learning``.

Single-file by design — the inline ``LearningConfig`` keeps this agent
self-contained instead of leaking demo-only schema settings into
``learning/schemas/``.

Gated by ``IXORA_ENABLE_LEARNING_DEMO=true`` in ``app.registry``; not
wired into team routing.

Test:
    IXORA_ENABLE_LEARNING_DEMO=true uv run python -m agents.experimental.ibmi_learning
"""

from agno.agent import Agent
from agno.learn import LearningMode
from agno.skills import LocalSkills, Skills

from agents.base import _AGENT_DEFAULTS, agent_db, get_model
from agents.config import (
    DEFAULT_MODEL_ID,
    SKILLS_DIR,
    SQL_CONFIRMATION_TOOLS,
    SQL_TOOLS,
    system_agent_id,
    system_agent_name,
)
from agents.utils.common import (
    DOMAIN_RULES,
    FORMATTING,
    GUARDRAILS,
    LEARNING,
    SQL_POLICY,
    WEB,
    build_instructions,
)
from agents.utils.toolsets import collect_tools, ixora_tools
from agents.utils.web_context import web_tools
from learning import get_learning
from learning.factory import LearningConfig

# =============================================================================
# Agent Configuration
# =============================================================================

# AGENT_ID MUST be a module-level string assignment for AST extraction in
# ``app.registry._extract_string_constant``. Do NOT wrap in a function or
# class, do NOT make it an f-string or computed expression.
AGENT_ID = "ibmi-learning"
NAME = system_agent_name("IBM i Learning Agent")

DESCRIPTION = """\
Experimental expo-floor agent that teaches IBM i concepts, runs SQL, and \
captures user-contributed "hidden gems / gotchas / fun facts" via explicit \
save_learning calls so the knowledge persists for future visitors. R&D only \
— not wired into team routing.\
"""

# =============================================================================
# Instructions (shared blocks + mission file)
# =============================================================================

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    DOMAIN_RULES,
    SQL_POLICY,
    LEARNING,
    FORMATTING,
    WEB,
    agent_id=AGENT_ID,
)

# =============================================================================
# Tools — SQL discovery toolsets + full SQL suite + Parallel.ai web research
# =============================================================================

tools = collect_tools(
    ixora_tools(
        [
            "sysadmin_discovery",
            "sysadmin_browse",
            "sysadmin_search",
            "db_application",
        ],
        include_tools=SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    *web_tools(),
)

# =============================================================================
# Skills — Schema exploration + new IBM i concepts learning skill
# =============================================================================

LEARNING_SKILLS = [
    "schema-exploration",
    "ibmi-concepts-learning",
]

skills = Skills(
    loaders=[
        LocalSkills(str(SKILLS_DIR / skill_name)) for skill_name in LEARNING_SKILLS
    ]
)

# =============================================================================
# Learning — inline config (single-file rule). All stores AGENTIC; the
# agent's instructions tell it when to invoke ``save_learning`` explicitly.
# Haiku handles extraction when AGENTIC fires so latency stays low at the
# expo booth.
# =============================================================================

HAIKU_MODEL_ID = "anthropic:claude-haiku-4-5"

LEARNING_CONFIG = LearningConfig(
    mode=LearningMode.AGENTIC,
    user_profile_mode=LearningMode.AGENTIC,
    user_memory_mode=LearningMode.AGENTIC,
    entity_memory_mode=LearningMode.AGENTIC,
    session_context_mode=LearningMode.AGENTIC,
    learned_knowledge_mode=LearningMode.AGENTIC,
    decision_log_mode=LearningMode.AGENTIC,
    learning_model=get_model(HAIKU_MODEL_ID),
    extra_instructions={
        "learned_knowledge": (
            "Prefer durable, reusable IBM i knowledge: 'gems', gotchas, "
            "version-specific quirks, and fun facts contributed by expo "
            "visitors. Tag visitor-contributed entries with [expo-gem] in "
            "the title so they are distinguishable from agent-derived "
            "insights. Capture release/version applicability when known."
        ),
    },
)

# =============================================================================
# Module References
# =============================================================================

learning = get_learning(LEARNING_CONFIG)
agent_model = get_model(model_id=DEFAULT_MODEL_ID)
followup_model = get_model(model_id=HAIKU_MODEL_ID)

# =============================================================================
# Agent Instance — fresh Agent(...), not cloned. Followups configured on
# Haiku so the agent can suggest one clarifying question per visitor-shared
# gem (release? source?) before calling save_learning.
# =============================================================================

ibmi_learning_agent = Agent(
    id=system_agent_id(AGENT_ID),
    name=NAME,
    model=agent_model,
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    skills=skills,
    db=agent_db,
    learning=learning,
    followups=True,
    num_followups=2,
    followup_model=followup_model,
    **_AGENT_DEFAULTS,
)

if __name__ == "__main__":
    ibmi_learning_agent.print_response(
        "Tell me something cool about IBM i I might not already know.",
        stream=True,
    )
