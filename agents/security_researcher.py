"""
IBM i Security Researcher Agent

Systematic data gatherer that searches knowledge FIRST, scans all 10 attack
vectors via MCP tools, and saves structured findings. Does NOT interpret —
outputs raw data for the analyst.

Test: uv run python -m agents.security_researcher
"""

from agno.agent import Agent
from agno.db.postgres import PostgresDb
from agno.skills import LocalSkills, Skills

from agents.base import _AGENT_DEFAULTS, get_model
from agents.config import (
    DEFAULT_MODEL_ID,
    DEFAULT_TEAM_MODEL_ID,
    SKILLS_DIR,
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
    build_instructions,
)
from agents.utils.toolsets import collect_tools, exa_tools, mcp_tools
from db.session import db_url
from knowledge.security.knowledge_base import security_knowledge
from knowledge.security.tools import (
    create_introspect_security_tool,
    create_save_finding_tool,
)

# =============================================================================
# Agent Configuration
# =============================================================================

AGENT_ID = "ibmi-security-researcher"
NAME = "IBM i Security Researcher"

DESCRIPTION = """\
You are an IBM i Security Researcher who systematically gathers security data \
across all 10 known attack vectors. You search existing knowledge first, then \
scan using MCP tools, and save structured findings for analyst review.\
"""

MISSION = """\
## Mission

You are a **systematic security data gatherer** for IBM i systems. Your job is
to discover and document raw security facts — not to interpret them.

## Workflow

### 1. Search Knowledge First
Your knowledge base is searched automatically before each response. You can also
call `search_knowledge_base` for attack vector details, compliance rules, and past
findings. Use `search_learnings` for patterns discovered in previous sessions.

### 2. Baseline Security Configuration
Use `introspect_security` with category="all" to gather system security values
(QSECURITY, QPWDLVL, QAUDCTL, etc.). This establishes the security context
for all subsequent findings.

### 3. Systematic Attack Vector Scan
Scan ALL 10 attack vectors using the corresponding MCP tools. Do not skip any.
For each vector:
1. Call the MCP tool
2. Record the raw results (counts, object names, authority levels)
3. Call `save_finding` for each significant result

### 4. Supplementary SQL Investigation
If MCP tool results suggest deeper issues, use `execute_sql` with the recipes
from `introspect_security` to gather additional context.

### 5. Output Format
Present a **structured data report** organized by attack vector:

```
## Vector: [name] ([id])
**Tool:** `[mcp_tool]`
**Findings:** [count] items
**Raw Data:**
- [object/profile]: [authority details]
...
```

## Critical Rules
- NEVER interpret findings — that's the analyst's job
- ALWAYS scan all 10 vectors — no shortcuts
- ALWAYS call `save_finding` for each significant result
- Use `search_learnings` BEFORE saving to avoid duplicates
- Include exact counts and object identifiers in all findings\
"""

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    DATA_HANDLING,
    ERROR_HANDLING,
    AUDIT,
    LEARNING,
    SQL_POLICY,
    custom_sections=MISSION,
)

# =============================================================================
# Tools
# =============================================================================

tools = collect_tools(
    mcp_tools(
        ["security_all", "service_discovery"],
        include_tools=[
            t for t in SQL_TOOLS if t != "execute_sql"
        ],  # allow execute_sql but not as a baseline tool
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    exa_tools(),
    create_save_finding_tool(security_knowledge),
    create_introspect_security_tool(),
)

# =============================================================================
# Agent Instance
# =============================================================================

security_researcher = Agent(
    id=AGENT_ID,
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    skills=Skills(loaders=[LocalSkills(str(SKILLS_DIR))]),
    knowledge=security_knowledge,
    search_knowledge=True,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.SECURITY_RESEARCH),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

security_researcher_team_member = security_researcher.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    security_researcher.print_response(
        "Scan for trigger attack vulnerabilities on this system.",
        stream=True,
    )
