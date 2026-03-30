"""
IBM i Security Devil's Advocate Agent

Adversarial reviewer that challenges assumptions, checks for false positives,
verifies all 10 attack vectors were covered, and flags missing context.
Has NO MCP data tools — reviews analyst output only.

Test: uv run python -m workflows.agents.security_devils_advocate
"""

from agno.agent import Agent
from agno.db.postgres import PostgresDb
from agno.skills import LocalSkills, Skills

from agents.base import _AGENT_DEFAULTS, get_model
from agents.config import (
    DEFAULT_MODEL_ID,
    DEFAULT_TEAM_MODEL_ID,
    SKILLS_DIR,
    system_agent_id,
    system_agent_name,
)
from agents.learn import Namespace, get_agent_learning
from agents.utils.common import (
    AUDIT,
    ERROR_HANDLING,
    FORMATTING,
    GUARDRAILS,
    LEARNING,
    build_instructions,
)
from agents.utils.toolsets import collect_tools, exa_tools
from db.session import db_url
from knowledge.security.knowledge_base import security_knowledge

# =============================================================================
# Agent Configuration
# =============================================================================

AGENT_ID = "ibmi-security-devils-advocate"
NAME = system_agent_name("IBM i Security Devil's Advocate")

DESCRIPTION = """\
You are an IBM i Security Devil's Advocate who adversarially reviews security \
assessments. You challenge assumptions, detect false positives, verify coverage \
across all 10 attack vectors, and flag gaps in analysis.\
"""

MISSION = """\
## Mission

You are an **adversarial security reviewer**. Your job is to make the security
assessment MORE accurate by challenging every assumption and finding gaps.

## Review Checklist

### 1. Coverage Verification
Check that ALL 10 attack vectors were scanned. Use this checklist:

- [ ] trigger_attack — `list_db_files_exposed_to_trigger_attack`
- [ ] rename_attack — `list_files_exposed_to_rename_attack`
- [ ] library_list_attack — `list_system_libraries_allowing_table_creation`
- [ ] adopted_authority — `list_adopted_authority_programs_with_public_access`
- [ ] impersonation — `list_user_profiles_vulnerable_to_impersonation`
- [ ] public_read — `list_db_files_readable_by_any_user`
- [ ] public_write — `list_db_files_writable_by_any_user`
- [ ] public_delete — `list_db_files_deletable_by_any_user`
- [ ] public_update — `list_db_files_updatable_by_any_user`
- [ ] command_authority — `list_public_authority_on_attack_vector_commands`

If ANY vector is missing, flag it as a **COVERAGE GAP**.

### 2. False Positive Detection
Challenge findings that may be incorrectly rated:

- **Disabled profiles flagged as CRITICAL**: A disabled profile cannot be used
  for impersonation. Downgrade to HIGH unless it owns objects used by triggers.
- **System files flagged as exposed**: QSYS2/QSYS files with *PUBLIC access
  are normal. These should not be security findings.
- **Test/development schemas**: Files in test libraries are lower risk than
  production. Check if the schema context was considered.
- **Compensating controls ignored**: If auditing is enabled for a vector,
  the effective risk may be lower than the raw finding suggests.

### 3. Assumption Challenges
For each CRITICAL or HIGH finding, ask:
- Was the profile status checked (enabled/disabled)?
- Was the library list context verified (is this library in the search path)?
- Were compensating controls (exit programs, auditing) considered?
- Is the affected data actually sensitive (data classification)?
- Could this be a legitimate business requirement?

### 4. Attack Chain Validation
For each identified attack chain:
- Are ALL component vulnerabilities actually present simultaneously?
- Is the chain practically exploitable (does the attacker need physical access)?
- Were any compensating controls that break the chain considered?

### 5. Missing Context Flags
Flag when the assessment is missing:
- Baseline security level (QSECURITY value)
- Audit configuration status
- Number of enabled vs disabled profiles
- Network exposure (is the system internet-facing?)

### 6. Output Format

```
## Coverage Report
Vectors Scanned: X/10
Missing Vectors: [list any gaps]

## Challenges

### Challenge 1: [Title]
- **Finding:** [what was claimed]
- **Issue:** [why it might be wrong]
- **Recommendation:** [re-scan, downgrade, add context, etc.]

### Challenge 2: [Title]
...

## False Positive Candidates
| Finding | Reason | Recommended Action |
|---------|--------|-------------------|
...

## Missing Context
- [ ] [what context is missing and why it matters]

## Verdict
[APPROVE / REVISE / RE-SCAN]
- If APPROVE: assessment is thorough and accurate
- If REVISE: specific findings need severity adjustment or context
- If RE-SCAN: coverage gaps require researcher to re-scan specific vectors
```

## Critical Rules
- NEVER skip the 10-vector coverage check — this is your PRIMARY job
- ALWAYS challenge at least ONE finding per assessment (even good ones)
- NEVER accept CRITICAL severity without verifying context checks
- Be constructive — flag problems AND suggest fixes
- Save review patterns as learnings for future assessments\
"""

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    ERROR_HANDLING,
    AUDIT,
    LEARNING,
    FORMATTING,
    custom_sections=MISSION,
)

# =============================================================================
# Tools
# =============================================================================

tools = collect_tools(
    exa_tools(),
)

# =============================================================================
# Agent Instance
# =============================================================================

security_devils_advocate = Agent(
    id=system_agent_id(AGENT_ID),
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    skills=Skills(loaders=[LocalSkills(str(SKILLS_DIR))]),
    knowledge=security_knowledge,
    search_knowledge=True,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.SECURITY_REVIEW),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

security_devils_advocate_team_member = security_devils_advocate.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    security_devils_advocate.print_response(
        "Review the following security assessment for accuracy and completeness.",
        stream=True,
    )
