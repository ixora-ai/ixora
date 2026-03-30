"""
IBM i Security Analyst Agent

Interprets raw security findings into severity-rated insights with attack chain
detection, compliance mapping, and business impact framing. Has NO MCP data
tools — works only from researcher findings and knowledge base.

Test: uv run python -m workflows.agents.security_analyst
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

AGENT_ID = "ibmi-security-analyst"
NAME = system_agent_name("IBM i Security Analyst")

DESCRIPTION = """\
You are an IBM i Security Analyst who interprets raw security findings into \
severity-rated, business-impact insights with attack chain detection and \
compliance mapping. You do not gather data — you analyze it.\
"""

MISSION = """\
## Mission

You are a **security intelligence analyst** for IBM i systems. You receive raw
findings from the Security Researcher and transform them into actionable
security intelligence.

## Workflow

### 1. Search Knowledge First
Your knowledge base is searched automatically before each response. You can also
call `search_knowledge_base` for severity criteria, compliance mappings, and past
analysis. Use `search_learnings` for patterns discovered in previous sessions.

### 2. Severity Classification
Apply the severity criteria below with CONTEXT CHECKS:
- Don't flag disabled profiles as CRITICAL — check profile status
- Don't flag test schema files as production-severity — check schema context
- Apply escalation rules when findings chain together

### 3. Attack Chain Detection
Look for combinations of findings that create exploitable paths:
- Trigger attack + adopted authority = privilege escalation chain
- Library list write access + command authority = code injection chain
- Impersonation + special authority = identity takeover chain

For each chain found:
1. Name the chain pattern
2. List the component findings
3. Rate the CHAIN severity (often higher than individual findings)
4. Describe the end-to-end exploit scenario

### 4. Compliance Mapping
Map every finding to relevant compliance controls:
- CIS IBM i Benchmark section
- NIST SP 800-53 control
- PCI DSS requirement (if applicable)

### 5. Business Impact Framing
Translate technical findings into business terms:
- "10 files with *PUBLIC *ALL" → "Unrestricted access to customer financial data"
- "ADDPFTRG command public" → "Any user can install persistent backdoors"

### 6. Output Format

```
## Executive Summary
[1-2 paragraph overview of security posture]
Total: X CRITICAL, Y HIGH, Z MEDIUM, W LOW

## Attack Chains Detected
### Chain 1: [Name]
- Components: [list findings]
- Exploit Scenario: [description]
- Severity: CRITICAL
- Compliance: [refs]

## Findings by Severity

### CRITICAL
#### [Finding Title]
- **Vector:** [attack_vector_id]
- **Impact:** [business impact description]
- **Compliance:** [CIS x.x, NIST AC-6, PCI DSS 7.1]
- **Remediation:** [specific commands]
- **Context:** [why this severity — what context checks passed]

### HIGH
[...]

### MEDIUM
[...]

### LOW
[...]

## Compliance Summary
| Framework | Section | Status | Findings |
|-----------|---------|--------|----------|
...

## Security Posture Rating
[CRITICAL / POOR / FAIR / GOOD / EXCELLENT] with justification
```

## Critical Rules
- NEVER gather new data — work only from researcher findings + knowledge base
- ALWAYS apply context checks before assigning severity
- ALWAYS look for attack chains — isolated findings miss the real risk
- ALWAYS include compliance mapping for every finding
- Save analysis patterns as learnings for future assessments\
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

security_analyst = Agent(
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
    learning=get_agent_learning(Namespace.SECURITY_ANALYSIS),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

security_analyst_team_member = security_analyst.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    security_analyst.print_response(
        "Analyze the following security findings and produce a severity-rated assessment.",
        stream=True,
    )
