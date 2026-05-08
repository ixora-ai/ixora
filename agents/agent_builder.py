"""
IBM i Agent Builder

Helps users create custom IBM i agents by introspecting the target system,
generating YAML tool definitions, and registering agent configurations
via the AgentOS components API. Local-only — requires the ``ibmi`` CLI.

Test: uv run python -m agents.agent_builder
"""

from agno.agent import Agent

from agents.base import _AGENT_DEFAULTS, agent_db, get_model
from agents.config import DEFAULT_MODEL_ID, system_agent_id, system_agent_name
from agents.tools.builder import AgentBuilderTools
from agents.tools.ibmi_cli import IBMiCLITools
from agents.utils.common import FORMATTING, GUARDRAILS, WEB, build_instructions
from agents.utils.toolsets import collect_tools
from agents.utils.web_context import web_tools
from learning import get_learning

# =============================================================================
# Agent Configuration
# =============================================================================

AGENT_ID = "ibmi-agent-builder"
NAME = system_agent_name("IBM i Agent Builder")

DESCRIPTION = """\
Helps users create new IBM i agents by introspecting the target system, \
generating YAML tool definitions from SQL scripts, and registering agent \
configurations via the components API.\
"""

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    FORMATTING,
    WEB,
    agent_id=AGENT_ID,
)

# =============================================================================
# Tools — IBM i CLI + agent builder + Parallel.ai web research sub-agent
# =============================================================================

tools = collect_tools(
    IBMiCLITools(),
    AgentBuilderTools(),
    *web_tools(),
)

# =============================================================================
# Module References
# =============================================================================

learning = get_learning()
agent_model = get_model(model_id=DEFAULT_MODEL_ID)

# =============================================================================
# Agent Instance
# =============================================================================

agent_builder_agent = Agent(
    id=system_agent_id(AGENT_ID),
    name=NAME,
    model=agent_model,
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    db=agent_db,
    learning=learning,
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Standalone test
# =============================================================================

if __name__ == "__main__":
    agent_builder_agent.print_response("What tools do you have access to?", stream=True)
