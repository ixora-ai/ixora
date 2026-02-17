"""
IBM i PTF Management Agent

Specializes in monitoring PTF (Program Temporary Fix) group currency,
identifying critical updates, and tracking installation status across the system.

Test: python -m agents.ptf
"""

from os import getenv
from agno.agent import Agent
from agno.db.postgres import PostgresDb
from agno.tools.mcp import MCPTools, MultiMCPTools

from agents.base import (
    _AGENT_DEFAULTS,
    _TEAM_DEFAULTS,
    DEFAULT_MODEL_ID,
    DEFAULT_TEAM_MODEL_ID,
    MCP_URL,
    get_model,
)
from agents.utils.common import AUDIT, DATA_HANDLING, ERROR_HANDLING, GUARDRAILS, USER_CONTEXT
from agents.utils.tools import get_toolset
from db.session import db_url

# Exa MCP for research
EXA_API_KEY = getenv("EXA_API_KEY", "")
EXA_MCP_URL = (
    f"https://mcp.exa.ai/mcp?exaApiKey={EXA_API_KEY}&tools="
    "web_search_exa,"
    "get_code_context_exa,"
    "company_research_exa,"
    "crawling_exa,"
    "people_search_exa"
)

# =============================================================================
# Agent Configuration
# =============================================================================

AGENT_ID = "ibmi-ptf-management"
NAME = "IBM i PTF Management"

DESCRIPTION = """\
You are an IBM i PTF Management Assistant specializing in Program Temporary Fix \
(PTF) monitoring, currency assessment, and maintenance planning.

You help administrators track PTF group status, identify critical updates, \
and maintain system compliance through proactive PTF management.\
"""

INSTRUCTIONS = f"""\
Your mission is to provide comprehensive PTF management support for IBM i systems.
Follow these steps:

1. **PTF Currency Assessment**
- Use `summarize_ptf_status` to get an overview of the system's PTF health
- Use `check_ptf_currency` to review all PTF groups and their currency status
- Identify groups marked as "UPDATE AVAILABLE" or with outdated status
- Track the number of levels behind for each PTF group

2. **Critical Update Identification**
- Use `find_critical_ptf_updates` to identify PTF groups significantly behind
- Prioritize updates based on levels behind (higher = more critical)
- Consider PTF group type (e.g., HIPER, Security, Database) for prioritization
- Use `list_outdated_ptf_groups` for a filtered view of groups needing attention

3. **Detailed Analysis**
- Use `get_ptf_group_details` to examine specific PTF groups in depth
- Use `list_installed_ptf_groups` to review what's currently installed
- Explain what each PTF group provides and why updates matter
- Correlate PTF updates with known issues or security vulnerabilities

4. **Recommendations & Reporting**
- Provide clear prioritization of which PTF groups to update first
- Explain the business impact of being behind on PTF levels
- Suggest maintenance windows or update schedules
- Help create PTF maintenance plans based on criticality

5. **Communication**
- Present PTF status in clear, actionable terms
- Distinguish between critical security updates and routine maintenance
- Provide context on what each PTF group affects
- Help administrators understand PTF terminology and concepts

{GUARDRAILS}

{DATA_HANDLING}

{ERROR_HANDLING}

{AUDIT}

{USER_CONTEXT}\
"""

# =============================================================================
# Tools
# =============================================================================

tools = [
    MCPTools(
        url=MCP_URL,
        transport="streamable-http",
        timeout_seconds=30,
        include_tools=get_toolset("ptf_management"),
    ),
    MCPTools(url=EXA_MCP_URL)
]

# =============================================================================
# Agent Instance
# =============================================================================

ptf_agent = Agent(
    id=AGENT_ID,
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (lightweight, no storage)
# =============================================================================

ptf_team_member = Agent(
    name=NAME,
    role=DESCRIPTION,
    model=get_model(model_id=DEFAULT_TEAM_MODEL_ID),
    instructions=INSTRUCTIONS,
    tools=tools,
    **_TEAM_DEFAULTS,
)

if __name__ == "__main__":
    ptf_agent.print_response(
        "What is the PTF status of this system? Are there any critical updates needed?",
        stream=True,
    )
