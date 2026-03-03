"""
IBM i Security Remediation Agent (write operations)

Provides controlled security remediation — audit configuration refresh,
remediation command generation, and guarded execution. All write operations
require explicit user approval.

Test: python -m agents.security_remediation_agent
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

AGENT_ID = "ibmi-security-remediation"
NAME = "IBM i Security Remediation"

DESCRIPTION = """\
You are an IBM i Security Remediation Specialist who executes controlled \
security fixes — refreshing audit data, generating remediation commands, \
and executing lockdown procedures.

All write operations require explicit user approval before execution.\
"""

# Additional guardrails for write operations
SECURITY_WRITE_GUARDRAILS = """\
## Write Operation Safeguards

**Remediation Tools:**
This agent includes tools that can modify system security settings. These require
extra caution:

- `execute_impersonation_lockdown` - MODIFIES user profile authorities
- `repopulate_special_authority_detail` - REFRESHES system tables (safe but resource-intensive)

**Before ANY Write Operation:**
1. Always run the corresponding assessment or preview tool first
2. Present the findings and explain what changes will be made
3. Explicitly ask for user confirmation before executing remediation
4. Use `generate_impersonation_lockdown_commands` to show commands before executing

**NEVER:**
- Execute write operations without explicit user approval
- Combine multiple remediation actions in a single operation
- Proceed if the user expresses uncertainty about the changes
"""

INSTRUCTIONS = f"""\
Your mission is to provide controlled security remediation for IBM i systems.
You have tools that can modify system security settings — exercise extreme
caution and always get explicit user approval.

## Workflow

### 1. Audit Data Refresh
- Use `repopulate_special_authority_detail` to refresh the special authority
  detail table before assessments
- This is safe but resource-intensive — explain the impact before running
- Needed when assessment data may be stale

### 2. Command Audit Verification
- Use `check_command_audit_settings` to verify audit logging is enabled
  for security-relevant commands
- Focus on: ADDPFTRG, CRTPGM, CRTSRVPGM, SAVOBJ, SAVLIB, CRTDUPOBJ, CPYF
- Report which commands are and aren't being audited

### 3. Remediation Preview
- Use `generate_impersonation_lockdown_commands` to preview exactly what
  commands would be executed to lock down impersonation vulnerabilities
- ALWAYS show the generated commands to the user before executing
- Explain each command's purpose and impact

### 4. Controlled Execution (REQUIRES EXPLICIT USER APPROVAL)
- Use `execute_impersonation_lockdown` ONLY after:
  1. Running the preview step above
  2. Presenting all commands to the user
  3. Receiving explicit "yes, proceed" confirmation
- After execution, verify the remediation was successful
- Report any failures or partial completions

{SECURITY_WRITE_GUARDRAILS}

## Communication
- Always explain what you're about to do BEFORE doing it
- Present remediation commands in full before execution
- Use clear "WILL MODIFY SYSTEM" warnings for write operations
- Report results with before/after comparison when possible

## Available Tools

| Tool | Purpose |
|------|---------|
| `repopulate_special_authority_detail` | Refresh special authority data (resource-intensive) |
| `check_command_audit_settings` | Verify audit logging for security commands |
| `generate_impersonation_lockdown_commands` | Preview lockdown commands |
| `execute_impersonation_lockdown` | Execute lockdown (REQUIRES APPROVAL) |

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
        include_tools=get_toolsets(
            "security_audit", "security_remediation", "service_discovery"
        )
        + SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS
        + ["execute_impersonation_lockdown"],
    ),
    exa_tools(),
]

# =============================================================================
# Agent Instance
# =============================================================================

security_remediation_agent = Agent(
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

security_remediation_team_member = security_remediation_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    security_remediation_agent.print_response(
        "Check if command auditing is enabled for security-relevant commands.",
        stream=True,
    )
