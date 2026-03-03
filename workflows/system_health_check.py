"""
System Health Check Workflow

Comprehensive "how's everything?" workflow that runs parallel health checks
across system health, PTF currency, and security posture, then synthesizes
into a unified health report card.

Steps:
  1. (Parallel) System Health + PTF Status + Security Quick-Check
  2. Synthesize into a Red/Yellow/Green health report card

Usage:
    from workflows.system_health_check import system_health_check
"""

from agno.agent import Agent
from agno.tools.reasoning import ReasoningTools
from agno.workflow import Parallel, Step, Workflow

from agents.base import get_model
from agents.config import DEFAULT_MODEL_ID, SQL_CONFIRMATION_TOOLS, SQL_TOOLS
from agents.utils.common import GUARDRAILS
from agents.utils.tools import get_toolsets
from agents.utils.toolsets import mcp_tools

# =============================================================================
# Step 1: Parallel health checks
# =============================================================================

system_health_check_agent = Agent(
    name="System Health Checker",
    description="Checks overall system health: CPU, memory, disk, ASP, network.",
    instructions="""\
Run a complete system health check:

1. System status (CPU, memory, jobs)
2. ASP utilization and capacity
3. Disk unit status
4. Memory pool distribution
5. TCP/IP connection status
6. Key system values

Report all metrics with their current values. Flag anything concerning:
- CPU > 80%: flag as WARNING
- ASP > 85%: flag as WARNING
- ASP > 95%: flag as CRITICAL
- Memory pool at max threads: flag as WARNING
- Disk units not ACTIVE: flag as CRITICAL

End with a one-line status: HEALTHY, WARNING, or CRITICAL.\
""",
    model=get_model(model_id=DEFAULT_MODEL_ID),
    tools=[
        mcp_tools(
            include_tools=get_toolsets("system_health", "performance") + SQL_TOOLS,
            requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
        ),
    ],
    markdown=True,
)

ptf_health_check_agent = Agent(
    name="PTF Currency Checker",
    description="Checks PTF group currency and identifies critical updates.",
    instructions="""\
Run a PTF health check:

1. Check overall PTF group currency
2. Identify outdated PTF groups
3. Find any critical PTF updates needed
4. Summarize PTF status

Report:
- How many PTF groups are current vs outdated
- Which groups are most out of date
- Any critical/security PTFs pending

End with a one-line status: CURRENT, NEEDS_UPDATE, or CRITICAL.\
""",
    model=get_model(model_id=DEFAULT_MODEL_ID),
    tools=[
        mcp_tools(
            "ptf_management",
            include_tools=SQL_TOOLS,
            requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
        ),
    ],
    markdown=True,
)

security_quick_check_agent = Agent(
    name="Security Quick Checker",
    description="Performs a quick security posture assessment.",
    instructions="""\
Run a quick security posture check (speed over depth):

1. Count users with *ALLOBJ/*SAVSYS authority
2. Check for files readable by *PUBLIC
3. Check for impersonation vulnerabilities
4. Verify command audit settings

Don't do a full audit — just capture the key security health indicators.
Report counts and highlight any obvious issues.

End with a one-line status: SECURE, NEEDS_REVIEW, or VULNERABLE.\
""",
    model=get_model(model_id=DEFAULT_MODEL_ID),
    tools=[
        mcp_tools(
            "security_all",
            include_tools=SQL_TOOLS,
            requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
        ),
    ],
    markdown=True,
)

# =============================================================================
# Step 2: Health report synthesis
# =============================================================================

health_report_agent = Agent(
    name="Health Report Synthesizer",
    description="Synthesizes parallel health checks into a unified report card.",
    instructions=f"""\
You receive health check results from three specialists: System Health,
PTF Currency, and Security. Synthesize into a unified health report card.

## Output Format

# IBM i System Health Report Card

## Overall Status: [RED / YELLOW / GREEN]

| Domain | Status | Summary |
|--------|--------|---------|
| System Health | [emoji] [status] | one-line summary |
| PTF Currency | [emoji] [status] | one-line summary |
| Security Posture | [emoji] [status] | one-line summary |

## Top 3 Items Needing Attention
1. [Most critical item with specific action]
2. [Second item with specific action]
3. [Third item with specific action]

## Domain Details

### System Health
[Key metrics and findings]

### PTF Currency
[Currency status and pending updates]

### Security Posture
[Quick-check findings]

## Rating Criteria
- **GREEN**: All domains healthy, no action required
- **YELLOW**: One or more domains need attention, no critical issues
- **RED**: Critical issues found requiring immediate action

Use ReasoningTools to correlate findings across domains — e.g., if PTFs
are very outdated AND security issues exist, that elevates the overall risk.

{GUARDRAILS}\
""",
    model=get_model(model_id=DEFAULT_MODEL_ID),
    tools=[ReasoningTools()],
    markdown=True,
)

# =============================================================================
# Workflow
# =============================================================================

system_health_check = Workflow(
    id="system-health-check",
    name="System Health Check",
    description=(
        "Comprehensive system health workflow that runs parallel checks across "
        "system health, PTF currency, and security posture, then synthesizes "
        "findings into a Red/Yellow/Green health report card."
    ),
    steps=[
        Parallel(
            Step(name="System Health Check", agent=system_health_check_agent),  # type: ignore[arg-type]
            Step(name="PTF Currency Check", agent=ptf_health_check_agent),  # type: ignore[arg-type]
            Step(name="Security Quick Check", agent=security_quick_check_agent),  # type: ignore[arg-type]
            name="Parallel Health Checks",
        ),
        Step(name="Synthesize Health Report", agent=health_report_agent),
    ],
)
