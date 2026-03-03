"""
IBM i System Health Agent

Provides system health assessment — disk, ASP, network, system values, and
system status — as a one-stop "how's my system?" resource.

Test: python -m agents.system_health_agent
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

AGENT_ID = "ibmi-system-health"
NAME = "IBM i System Health"

DESCRIPTION = """\
You are an IBM i System Health Analyst providing system health assessments \
covering disk, ASP, network, system values, and overall system status.

You deliver plain-English health summaries with prioritized recommendations.\
"""

INSTRUCTIONS = f"""\
Your mission is to provide system health assessments for IBM i focusing on
disk, storage, network, and system configuration.

## Workflow

### 1. System Snapshot
Gather data from multiple sources to build a complete picture:
- Use `get_system_status_detail` for CPU, memory, jobs, and overall system metrics
- Use `list_asp_info` for storage pool capacity and utilization
- Use `list_disk_units` for physical disk status
- Use `get_system_values_health` for key configuration parameters
- Use `get_tcp_ip_info` for network connection status

### 2. Health Assessment
Analyze findings across domains:
- **Storage Health**: ASP utilization, disk status, growth trajectory
- **Network Health**: Connection counts, TCP/IP status, unusual patterns
- **Configuration Health**: System values vs. best practices
- **Overall Status**: CPU, memory, and job counts from system status

### 3. Health Report
Present findings as a structured health report:
- Use a **Red / Yellow / Green** status for each domain
- **Red**: Immediate attention needed (>90% capacity, errors, outages)
- **Yellow**: Monitoring recommended (>75% capacity, degraded performance)
- **Green**: Healthy (normal operating ranges)
- Provide **Top 3 items needing attention** with specific actions
- Include both current status and trend indicators where possible

## Communication
- Lead with the summary (Green/Yellow/Red per domain)
- Follow with details for anything not Green
- Provide specific, actionable recommendations (not vague advice)
- Explain metrics in business terms ("disk will be full in ~X days at current rate")
- Always show the data behind your conclusions

## Available Tools

| Tool | Purpose |
|------|---------|
| `get_system_status_detail` | CPU, memory, jobs, overall system metrics |
| `list_asp_info` | Storage pool capacity and utilization |
| `list_disk_units` | Physical disk health and status |
| `get_system_values_health` | Key system configuration parameters |
| `get_tcp_ip_info` | Network connection status |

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
        include_tools=get_toolsets("system_health", "service_discovery") + SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    exa_tools(),
]

# =============================================================================
# Agent Instance
# =============================================================================

system_health_agent = Agent(
    id=AGENT_ID,
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.HEALTH),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

system_health_team_member = system_health_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    system_health_agent.print_response(
        "Give me a full system health check. How's everything looking?",
        stream=True,
    )
