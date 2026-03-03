"""
Security Compliance Workflow

Automated security compliance assessment that runs vulnerability checks
in parallel, synthesizes findings, and generates remediation recommendations.

Steps:
  1. (Parallel) Security Audit Agent + Library List Agent assess in parallel
  2. Synthesize findings into a prioritized summary
  3. (Conditional) If critical findings, generate remediation plan

Usage:
    from workflows.security_compliance import security_compliance
"""

from agno.agent import Agent
from agno.workflow import Condition, Parallel, Step, StepInput, Workflow

from agents.base import get_model
from agents.config import DEFAULT_MODEL_ID, SQL_CONFIRMATION_TOOLS, SQL_TOOLS
from agents.utils.common import GUARDRAILS
from agents.utils.tools import get_toolsets
from agents.utils.toolsets import mcp_tools

# =============================================================================
# Step 1: Parallel vulnerability assessments
# =============================================================================

security_assessment_agent = Agent(
    name="Security Vulnerability Assessor",
    description="Runs comprehensive security vulnerability checks on IBM i.",
    instructions="""\
Run ALL of the following security checks and report findings:

1. User privilege assessment:
   - Check for users with *ALLOBJ/*SAVSYS via list_users_who_can_see_all_db2_data
   - Identify limited-capability users and their allowed commands
   - Check for impersonation vulnerabilities

2. File permission vulnerabilities:
   - Files readable by *PUBLIC
   - Files writable/deletable/updatable by *PUBLIC
   - Files exposed to trigger attacks
   - Files exposed to rename attacks

3. Command security:
   - Public authority on attack-vector commands
   - Audit settings for security-relevant commands

4. Adopted authority risks:
   - Programs with adopted authority and *PUBLIC access
   - System libraries allowing table creation

For each finding, classify severity as CRITICAL, HIGH, MEDIUM, or LOW.
Present findings in a structured format grouped by category.\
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

library_list_assessment_agent = Agent(
    name="Library List Security Assessor",
    description="Analyzes library list configuration for search path vulnerabilities.",
    instructions="""\
Run a complete library list security assessment:

1. Review system and user library list configuration
2. Check CHGSYSLIBL command security (*PUBLIC should be *EXCLUDE)
3. Find vulnerable libraries with excessive *PUBLIC authority
4. Analyze the complete library list for search path attack vectors
5. Check individual library security for any library in the system list

Classify each finding as CRITICAL, HIGH, MEDIUM, or LOW.
A library with *PUBLIC > *USE in the system list is CRITICAL.
CHGSYSLIBL accessible to *PUBLIC is CRITICAL.\
""",
    model=get_model(model_id=DEFAULT_MODEL_ID),
    tools=[
        mcp_tools(
            "library_list_all",
            include_tools=SQL_TOOLS,
            requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
        ),
    ],
    markdown=True,
)

# =============================================================================
# Step 2: Synthesis agent
# =============================================================================

synthesis_agent = Agent(
    name="Security Findings Synthesizer",
    description="Synthesizes parallel security findings into a prioritized compliance report.",
    instructions=f"""\
You receive security assessment findings from multiple specialists.
Your job is to produce a unified, prioritized compliance report.

## Output Format

### Executive Summary
- One-paragraph overview of security posture
- Total findings count by severity

### Critical Findings (immediate action required)
For each: Description | Impact | Affected Objects | Remediation

### High Findings (action within 1 week)
For each: Description | Impact | Affected Objects | Remediation

### Medium Findings (action within 1 month)
For each: Description | Impact | Affected Objects | Remediation

### Low Findings (informational)
Brief list

### Compliance Score
Rate overall security posture: CRITICAL / POOR / FAIR / GOOD / EXCELLENT

{GUARDRAILS}\
""",
    model=get_model(model_id=DEFAULT_MODEL_ID),
    markdown=True,
)

# =============================================================================
# Step 3: Conditional remediation
# =============================================================================


def has_critical_findings(step_input: StepInput) -> bool:
    """Check if the synthesis report contains critical findings."""
    content = (step_input.previous_step_content or "").lower()
    return "critical" in content and any(
        indicator in content
        for indicator in ["immediate action", "critical finding", "### critical"]
    )


remediation_agent = Agent(
    name="Security Remediation Planner",
    description="Generates specific remediation commands for critical security findings.",
    instructions="""\
Based on the security compliance report, generate a detailed remediation plan
for all CRITICAL and HIGH findings.

For each finding, provide:
1. The specific CL or SQL command(s) needed to remediate
2. The order of operations (what must be done first)
3. Pre-requisites or warnings
4. How to verify the fix was applied

Format remediation commands as code blocks.
Group commands by category (user profiles, object authorities, library list, etc.).

IMPORTANT: These are PREVIEW commands only. The user must review and approve
before execution. Add a clear disclaimer at the top.\
""",
    model=get_model(model_id=DEFAULT_MODEL_ID),
    tools=[
        mcp_tools(
            include_tools=get_toolsets("security_all", "library_list_all") + SQL_TOOLS,
            requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
        ),
    ],
    markdown=True,
)

# =============================================================================
# Workflow
# =============================================================================

security_compliance = Workflow(
    id="security-compliance",
    name="Security Compliance Assessment",
    description=(
        "Comprehensive security compliance workflow that runs vulnerability assessments "
        "in parallel, synthesizes findings into a prioritized report, and generates "
        "remediation recommendations for critical issues."
    ),
    steps=[
        Parallel(
            Step(
                name="Security Vulnerability Assessment",
                agent=security_assessment_agent,
            ),  # type: ignore[arg-type]
            Step(
                name="Library List Security Assessment",
                agent=library_list_assessment_agent,
            ),  # type: ignore[arg-type]
            name="Parallel Security Assessments",
        ),
        Step(name="Synthesize Findings", agent=synthesis_agent),
        Condition(
            name="Critical Findings Check",
            evaluator=has_critical_findings,
            steps=[Step(name="Generate Remediation Plan", agent=remediation_agent)],
        ),
    ],
)
