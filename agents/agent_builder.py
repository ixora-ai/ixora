"""
IBM i Agent Builder

Helps users create custom IBM i agents by introspecting the target system,
generating YAML tool definitions, and registering agent configurations
via the AgentOS components API. Local-only — requires the ``ibmi`` CLI.

Test: uv run python -m agents.agent_builder
"""

from agno.agent import Agent

from agents.base import _AGENT_DEFAULTS, default_storage, get_model
from agents.config import DEFAULT_MODEL_ID, system_agent_id, system_agent_name
from agents.tools.builder import AgentBuilderTools
from agents.tools.ibmi_cli import IBMiCLITools
from agents.utils.common import FORMATTING, GUARDRAILS, build_instructions
from agents.utils.toolsets import collect_tools
from learnings import Namespace, get_agent_learning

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
    agent_id=AGENT_ID,
)

# =============================================================================
# Tools
# =============================================================================

tools = collect_tools(
    IBMiCLITools(),
    AgentBuilderTools(),
)

# =============================================================================
# Agent Instance
# =============================================================================

agent_builder_agent = Agent(
    id=system_agent_id(AGENT_ID),
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    db=default_storage(),
    learning=get_agent_learning(Namespace.BUILDER),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Standalone test
# =============================================================================

if __name__ == "__main__":
    agent_builder_agent.print_response("What tools do you have access to?", stream=True)
