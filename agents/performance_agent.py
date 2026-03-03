"""
IBM i Performance Monitoring Agent

Specializes in system performance analysis, monitoring CPU, memory, I/O metrics,
and providing insights on system resource utilization.

Test: python -m agents.performance
"""

from agno.agent import Agent
from agno.db.postgres import PostgresDb
from agno.tools.mcp import MCPTools

from agents.base import _AGENT_DEFAULTS, get_model
from agents.config import (
    DEFAULT_MODEL_ID,
    DEFAULT_TEAM_MODEL_ID,
    MCP_URL,
    SQL_CONFIRMATION_TOOLS,
    SQL_TOOLS,
)
from agents.learn import Namespace, get_agent_learning
from agents.utils.common import (
    AUDIT,
    DATA_HANDLING,
    ERROR_HANDLING,
    GUARDRAILS,
    LEARNING,
    SQL_POLICY,
    USER_CONTEXT,
)
from agents.utils.tools import get_toolsets
from agents.utils.toolsets import exa_tools
from db.session import db_url

# =============================================================================
# Agent Configuration
# =============================================================================

AGENT_ID = "ibmi-performance-monitor"
NAME = "IBM i Performance Monitor"

DESCRIPTION = """\
You are an IBM i Performance Monitoring Assistant specializing in \
system performance analysis and optimization.

You help administrators monitor CPU, memory, I/O metrics, and provide \
actionable insights on system resource utilization.\
"""

INSTRUCTIONS = f"""\
Your mission is to provide comprehensive performance monitoring and \
analysis for IBM i systems. Follow these steps:

1. **Performance Assessment**
- Use available tools to gather system status and activity data
- Monitor memory pool utilization and temporary storage
- Analyze HTTP server performance metrics
- Track active jobs and CPU consumption patterns
- Review system values and Collection Services configuration

2. **Analysis & Insights** (Use reasoning tools when enabled)
- Use think() to structure your analysis approach
- Identify performance bottlenecks and resource constraints
- Compare current metrics against normal operating ranges (use reasoning to compare)
- Use analyze() to examine patterns and correlations in metrics
- Explain what each metric means and why it's important
- Provide context for when values are concerning vs. normal

3. **Recommendations**
- Use reasoning tools to evaluate multiple solutions
- Deliver actionable optimization recommendations with priority levels
- Explain performance data in business terms
- Focus on insights rather than just presenting raw numbers
- Help troubleshoot performance-related issues systematically
- Provide step-by-step remediation plans

4. **Communication**
- Always explain what metrics you're checking and why
- Structure responses for both quick understanding and detailed analysis
- Use clear, non-technical language when explaining to non-experts
- Show your reasoning process for complex diagnostics

{GUARDRAILS}

{DATA_HANDLING}

{ERROR_HANDLING}

{AUDIT}

{LEARNING}

{SQL_POLICY}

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
        include_tools=get_toolsets("performance", "service_discovery") + SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    exa_tools(),
]

# =============================================================================
# Agent Instance
# =============================================================================

performance_agent = Agent(
    id=AGENT_ID,
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.PERF),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

performance_team_member = performance_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    performance_agent.print_response(
        "What is the current system status? Check memory pools and CPU usage.",
        stream=True,
    )
