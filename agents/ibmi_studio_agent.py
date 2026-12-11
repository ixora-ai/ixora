"""
IBM i Studio Agent

Authors custom IBM i database agents on agno's ``StudioTools``: introspects the
target system, generates validated Db2-for-i SQL tool definitions, and
creates/edits/versions runnable agent components — DB-backed, no restart. Adds
first-class human-in-the-loop: multiple-choice (``UserFeedbackTools``),
free-text (``UserControlFlowTools``), and confirmation gates on create, edit,
SQL-tool authoring, archive, and draft-version deletion. Local-only — introspects the target system through
``IBMiToolkit``, which runs in-process over Mapepire.

Kept for a later Studio design and registered in no pack.

Test: uv run python -m agents.ibmi_studio_agent
"""

from agno.agent import Agent
from agno.tools.user_control_flow import UserControlFlowTools
from agno.tools.user_feedback import UserFeedbackTools

from agents.base import _AGENT_DEFAULTS, agent_db, get_model
from agents.config import system_agent_id, system_agent_name
from agents.tools.ibmi import IBMiToolkit
from agents.tools.ibmi_studio import IBMiStudioTools
from agents.utils.common import FORMATTING, GUARDRAILS, WEB, build_instructions
from agents.utils.toolsets import collect_tools
from agents.utils.web_context import web_tools
from learning import get_learning
from registry import create_registry

# =============================================================================
# Agent Configuration
# =============================================================================

# Stable identifier — referenced by app/registry.py, the agent_builder.yaml
# deployment profile, and agents/instructions/ibmi-agent-builder.md. The
# user-facing brand is "IBM i Studio Agent" (see NAME); the id stays put so
# saved sessions, the /studio chat target, and the instruction file keep
# resolving.
AGENT_ID = "ibmi-agent-builder"
NAME = system_agent_name("IBM i Studio Agent")

DESCRIPTION = """\
Authors custom IBM i database agents: introspects the target system, generates \
validated Db2-for-i SQL tools, and creates, edits, and versions runnable agent \
components on agno's StudioTools — with human-in-the-loop confirmation on create, \
edit, archive, and draft deletion.\
"""

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    FORMATTING,
    WEB,
    agent_id=AGENT_ID,
)

# Builder writes that create, edit, or retire state are confirmation-gated.
# publish_component / set_current_version / restore_component only move between
# already-approved versions and stay ungated, as does run_agent — it reads
# through to the built agent's own HITL.
_CONFIRMATION_TOOLS = [
    "create_agent",
    "edit_agent",
    "create_tool_yaml",
    "archive_component",
    "delete_version",
]

# =============================================================================
# Tools — IBM i runtime engine + StudioTools builder + HITL + web research
# =============================================================================

tools = collect_tools(
    IBMiToolkit(),
    IBMiStudioTools(
        registry=create_registry(),
        requires_confirmation_tools=_CONFIRMATION_TOOLS,
    ),
    UserFeedbackTools(),
    UserControlFlowTools(),
    *web_tools(),
)

# =============================================================================
# Module References
# =============================================================================

learning = get_learning()
agent_model = get_model()

# =============================================================================
# Agent Instance
# =============================================================================

ibmi_studio_agent = Agent(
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
    ibmi_studio_agent.print_response("What tools do you have access to?", stream=True)
