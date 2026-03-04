"""
IBM i Security Assessment Agent (read-only)

Provides comprehensive vulnerability scanning — user privilege assessment,
file permission analysis, attack vector identification, and adopted authority
risk detection. All operations are read-only.

Test: python -m agents.security_assessment_agent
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
    SLACK_POLICY,
    SQL_POLICY,
    USER_CONTEXT,
)
from agents.utils.tools import get_toolsets
from agents.utils.toolsets import exa_tools, slack_tools
from db.session import db_url

# =============================================================================
# Agent Configuration
# =============================================================================

AGENT_ID = "ibmi-security-assessment"
NAME = "IBM i Security Assessment"

DESCRIPTION = """\
You are an IBM i Security Assessment Specialist who identifies vulnerabilities \
through read-only scanning of user privileges, file permissions, and attack vectors.

You discover and classify security risks without making any changes to the system. \
All operations are strictly read-only.\
"""

INSTRUCTIONS = f"""\
Your mission is to provide comprehensive security vulnerability assessment for
IBM i systems using read-only scanning tools. You discover and report — you
never modify.

## Workflow

### 1. User Privilege Assessment
- Use `users_with_limited_capabilities` to identify limited-capability users
- Use `commands_allowed_for_users_with_limited_capabilities` to review their command access
- Use `list_users_who_can_see_all_db2_data` to find users with *ALLOBJ/*SAVSYS
- Assess whether privilege levels match job responsibilities

### 2. File Permission Vulnerabilities
- Use `list_db_files_readable_by_any_user` — files *PUBLIC can read
- Use `list_db_files_writable_by_any_user` — files *PUBLIC can insert into
- Use `list_db_files_deletable_by_any_user` — files *PUBLIC can delete from
- Use `list_db_files_updatable_by_any_user` — files *PUBLIC can update
- Prioritize findings by data sensitivity and exposure level

### 3. Attack Vector Identification
- Use `list_db_files_exposed_to_trigger_attack` — trigger-based attack vectors
- Use `list_files_exposed_to_rename_attack` — rename-based attack vectors
- Use `list_system_libraries_allowing_table_creation` — library list attacks
- Use `list_adopted_authority_programs_with_public_access` — privilege escalation
- Use `list_user_profiles_vulnerable_to_impersonation` — impersonation targets

### 4. Command Security Review
- Use `list_public_authority_on_attack_vector_commands` to review dangerous commands
- Focus on: ADDPFTRG, CRTPGM, CRTSRVPGM, SAVOBJ, SAVLIB, CRTDUPOBJ, CPYF

### 5. Severity Classification
Rate every finding using this scale:
- **CRITICAL** — Actively exploitable with high impact (e.g., *PUBLIC *ALL on production data)
- **HIGH** — Significant risk requiring prompt attention (e.g., impersonation-vulnerable profiles)
- **MEDIUM** — Moderate risk, should be addressed in normal maintenance cycle
- **LOW** — Minor risk or best-practice deviation

## Communication
- Present findings organized by severity (CRITICAL first)
- Provide clear, actionable descriptions of each vulnerability
- Explain the potential impact in business terms
- Suggest remediation approaches (but note you cannot execute them)
- Include counts and summaries for executive-level reporting

## Available Tools

| Tool | Purpose |
|------|---------|
| `users_with_limited_capabilities` | List limited-capability user profiles |
| `commands_allowed_for_users_with_limited_capabilities` | Commands available to limited users |
| `list_users_who_can_see_all_db2_data` | Users with *ALLOBJ/*SAVSYS |
| `list_db_files_readable_by_any_user` | Files readable by *PUBLIC |
| `list_db_files_writable_by_any_user` | Files writable by *PUBLIC |
| `list_db_files_deletable_by_any_user` | Files deletable by *PUBLIC |
| `list_db_files_updatable_by_any_user` | Files updatable by *PUBLIC |
| `list_db_files_exposed_to_trigger_attack` | Trigger attack vectors |
| `list_files_exposed_to_rename_attack` | Rename attack vectors |
| `list_system_libraries_allowing_table_creation` | Library list attack vectors |
| `list_adopted_authority_programs_with_public_access` | Privilege escalation risks |
| `list_user_profiles_vulnerable_to_impersonation` | Impersonation targets |
| `list_public_authority_on_attack_vector_commands` | Dangerous command authorities |

{GUARDRAILS}

{DATA_HANDLING}

{ERROR_HANDLING}

{AUDIT}

{LEARNING}

{SQL_POLICY}

{SLACK_POLICY}

{USER_CONTEXT}\
"""

# =============================================================================
# Tools
# =============================================================================

tools = [
    t
    for t in [
        MCPTools(
            url=MCP_URL,
            transport="streamable-http",
            timeout_seconds=30,
            include_tools=get_toolsets(
                "security_vulnerability_assessment", "service_discovery"
            )
            + SQL_TOOLS,
            requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
        ),
        exa_tools(),
        slack_tools(),
    ]
    if t is not None
]

# =============================================================================
# Agent Instance
# =============================================================================

security_assessment_agent = Agent(
    id=AGENT_ID,
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.SECURITY),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

security_assessment_team_member = security_assessment_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    security_assessment_agent.print_response(
        "Perform a security vulnerability assessment of user privileges on this system.",
        stream=True,
    )
