"""
IBM i Agent Builder

Helps users create custom IBM i database agents — introspects the target
system, generates validated SQL-based YAML tool definitions, and registers
agent configurations via the AgentOS components API. Local-only — introspects
the target system through the MCP-backed ``IBMiToolkit`` (ibmi-mcp-server).

Test: uv run python -m agents.ibmi_agent_builder
"""

from agno.agent import Agent

from agents.base import _AGENT_DEFAULTS, agent_db, get_model
from agents.config import DEFAULT_MODEL_ID, system_agent_id, system_agent_name
from agents.tools.builder import AgentBuilderTools
from agents.tools.ibmi import IBMiToolkit
from agents.utils.common import FORMATTING, GUARDRAILS, WEB, build_instructions
from agents.utils.toolsets import collect_tools
from agents.utils.web_context import web_tools
from learning import get_learning

# =============================================================================
# Agent Configuration
# =============================================================================

# Stable identifier — referenced by app/registry.py, the agent_builder.yaml
# deployment profile, and agents/instructions/ibmi-agent-builder.md. The
# user-facing brand is "IBM i Agent Builder" (see NAME); the id stays put.
AGENT_ID = "ibmi-agent-builder"
NAME = system_agent_name("IBM i Agent Builder")

DESCRIPTION = """\
Helps users create new IBM i database agents by introspecting the target \
system, generating validated SQL-based YAML tool definitions, and registering \
agent configurations via the components API.\
"""

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    FORMATTING,
    WEB,
    agent_id=AGENT_ID,
)

# =============================================================================
# Tools — IBM i toolkit (MCP) + agent builder + Parallel.ai web research sub-agent
# =============================================================================

tools = collect_tools(
    IBMiToolkit(),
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
