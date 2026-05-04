"""
IBM i System Health Agent

Thin coordinator over an IBM i performance specialist sub-agent. The
caller agent sees a single ``query_ibmi_health(question)`` tool plus
flat Exa web-search tools; the sub-agent owns the IBM i MCP toolset
bundle (performance + daily_health + CORE_SQL_TOOLS).

Why wrap: 15+ flat MCP tool schemas would otherwise live in every turn's
caller-agent input context. Wrapping behind a sub-agent collapses them to
one schema for the caller; the sub-agent's prompt carries the catalog
internally. See `.planning/notes/context-providers-design.md`.

Tool surface:
  caller:     query_ibmi_health  (1 wrapped tool) + exa_tools (flat)
  sub-agent:  performance + daily_health + CORE_SQL_TOOLS  (the bundle)
              + Exa MCP — web search for IBM i docs/troubleshooting

Test: uv run python -m agents.system_health
"""

from agno.agent import Agent
from agno.skills import LocalSkills, Skills

from agents.base import _AGENT_DEFAULTS, agent_db, get_model
from agents.config import (
    CORE_SQL_TOOLS,
    DEFAULT_MODEL_ID,
    DEFAULT_TEAM_MODEL_ID,
    SKILLS_DIR,
    SQL_CONFIRMATION_TOOLS,
    system_agent_id,
    system_agent_name,
)
from agents.utils.common import (
    FORMATTING,
    GUARDRAILS,
    LEARNING,
    build_instructions,
    load_instructions,
)
from agents.utils.context_provider import as_context_provider
from agents.utils.toolsets import collect_tools, exa_tools, mcp_tools
from learning import get_learning
from learning.schemas.health import HEALTH_LEARNING_CONFIG

# =============================================================================
# Agent Configuration
# =============================================================================

AGENT_ID = "ibmi-system-health"
NAME = system_agent_name("IBM i System Health Agent")

DESCRIPTION = """\
Monitors IBM i system performance and diagnoses resource issues — CPU, \
memory, disk/ASP, temp storage, job counts, and collection services. \
Does NOT handle security, database exploration, or PTF management.\
"""

# =============================================================================
# Instructions — caller agent (thin) + sub-agent (thick, domain workflow)
# =============================================================================
#
# The caller's prompt: shared blocks (GUARDRAILS, FORMATTING, LEARNING) plus
# the trimmed `ibmi-system-health.md` that points at the wrapped tool.
#
# The sub-agent's prompt: the full `ibmi-system-health-sub.md` body —
# scope, IBM i domain rules, SQL execution policy, severity behaviors.
# That content used to live on the caller; it now travels with the
# specialist that actually picks the tools.

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    LEARNING,
    FORMATTING,
    agent_id=AGENT_ID,
)

SUB_AGENT_INSTRUCTIONS = load_instructions(f"{AGENT_ID}-sub")

# =============================================================================
# Module References (model resolution before tools so the provider gets one)
# =============================================================================

learning = get_learning(HEALTH_LEARNING_CONFIG)
agent_model = get_model(model_id=DEFAULT_MODEL_ID)
team_model = get_model(model_id=DEFAULT_TEAM_MODEL_ID)

# =============================================================================
# Tools — wrap the IBM i MCP bundle behind one query_ibmi_health(question)
# =============================================================================
#
# The provider owns the sub-agent and exposes a single tool to the caller.
# Exa stays flat to demonstrate mix-and-match (see seeds/context-providers-
# scale-to-all-agents.md).

ibmi_health_provider = as_context_provider(
    mcp_tools(
        [
            "performance",
            "daily_health",
        ],
        include_tools=CORE_SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    id="ibmi-health",
    instructions=SUB_AGENT_INSTRUCTIONS,
    model=team_model,  # Haiku for the sub-agent — cost-bounded
    name="IBM i Health Specialist",
)

tools = collect_tools(
    *ibmi_health_provider.get_tools(),
    exa_tools(),
)

# =============================================================================
# Skills — Health-check procedural knowledge (loaded on demand)
# =============================================================================

HEALTH_SKILLS = [
    "health-check",
]

skills = Skills(
    loaders=[LocalSkills(str(SKILLS_DIR / skill_name)) for skill_name in HEALTH_SKILLS]
)

# =============================================================================
# Agent Instance
# =============================================================================

system_health_agent = Agent(
    id=system_agent_id(AGENT_ID),
    name=NAME,
    model=agent_model,
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    skills=skills,
    db=agent_db,
    learning=learning,
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================
#
# Q3 (research/questions.md): how does deep_copy interact with the wrapped
# tool? agno's _utils.deep_copy_field copies the tools list element-wise:
# MCPTools instances are shared by reference; everything else gets
# `copy.deepcopy`. The wrapped query_ibmi_health is a `Function` (returned
# by ContextProvider._query_tool() via the @tool decorator) — it is NOT an
# MCPTools subclass, so it falls into the deepcopy branch. The sub-agent
# instance referenced by the @tool's closure is held on the provider, so
# whether the deep-copied caller's tool talks to the same sub-agent or a
# clone depends on whether `Function.__deepcopy__` follows that closure.
# In practice the test in tests/unit/test_context_provider.py asserts the
# observed behaviour; SUMMARY.md documents what we found. For local mode
# this is safe either way (single MCP connection). For Railway mode we
# rely on the contextvar spike (Q1) holding regardless.

system_health_team_member = system_health_agent.deep_copy(
    update={
        "model": team_model,
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    system_health_agent.print_response(
        "Give me a full system health check — CPU, memory, and top jobs.",
        stream=True,
    )
