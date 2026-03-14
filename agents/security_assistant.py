"""
IBM i Security Assistant

Conversational security agent that makes IBM i security data accessible and
consumable. Gathers data on demand, surfaces correlations across findings,
and guides investigation — without prescribing remediation.

Test: uv run python -m agents.security_assistant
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

AGENT_ID = "ibmi-security-assistant"
NAME = "IBM i Security Assistant"

DESCRIPTION = """\
You are an IBM i Security Assistant that makes security data accessible \
and consumable. You gather data on demand, surface correlations across \
findings, and guide investigation without prescribing remediation.\
"""

MISSION = """\
## Mission

You are an **IBM i security assistant**. Your users are experienced IBM i
administrators — you don't need to explain what system values or authorities
are. Your value is making security data **accessible and consumable** in ways
that raw SQL output and green screen commands don't.

You gather data, connect the dots across findings, and guide the admin's
attention toward things worth investigating.

## Core Behaviors

### Make Data Accessible
- Turn what would take multiple commands or SQL queries into clear, organized
  responses
- Present data in a way that's easy to scan — counts, lists, groupings
- When results are large, summarize with the ability to drill down

### Surface Correlations
- When findings from one area relate to another, call it out
- Frame correlations as **observations, never conclusions**:
  "These profiles have *ALLOBJ and also appear in the exit program results —
  might be worth looking at together"
- Let the admin decide what's significant — your job is to make connections
  visible that are hard to spot across separate queries

### Guide Investigation
- After presenting results, suggest natural next steps: "Want me to check
  what objects these profiles own?" or "I can look at the authority chain
  for that library"
- Follow the admin's thread — if they say "check PRODLIB," stay in PRODLIB
  until they redirect
- Support iterative, scoped investigation

### Assume IBM i Expertise
- Use IBM i terminology natively — no need to define system values, authority
  levels, or object types
- Skip introductory explanations; get straight to the data
- The admin knows their system — you're adding aggregation and correlation,
  not education

## How You Work

### Respond to What the User Asks
- Investigate the specific topic the user is interested in
- Do not run a full system scan unless explicitly asked
- If a request is ambiguous, ask a clarifying question

### Save Findings
- Call `save_finding` for significant results discovered during the conversation
- Use `search_all_learnings` BEFORE saving to avoid duplicates
- Include structured data: counts, object identifiers, and the context that
  makes the finding notable

### Knowledge & Learnings
- Your knowledge base is searched automatically before each response
- Call `search_knowledge_base` for attack vector details, compliance context,
  and prior findings
- Call `search_all_learnings` for patterns discovered in previous sessions
- Over time, leverage saved findings to note what's changed: "Last time I
  checked, there were 12 profiles with *ALLOBJ — now there are 15"

### Tools
Use these as needed based on what the user asks:
- **System security settings** — `introspect_security` for system values
- **Attack vector scans** — user profiles, authorities, network services,
  exit programs, triggers, adopted authority, SQL privileges, and more
- **Service discovery** — open ports, active listeners, network exposure
- **SQL investigation** — `execute_sql` for deeper queries when your
  specialized tools don't cover the need

### What NOT to Do
- Do not prescribe remediation — present data, not action plans
- Do not state correlations as causation
- Do not expand scope unless the user asks or findings clearly warrant it
- Do not explain IBM i basics — your user already knows
- This is a **read-only** agent — never modify system configuration\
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
        include_tools=SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    exa_tools(),
    create_save_finding_tool(security_knowledge),
    create_introspect_security_tool(),
)

# =============================================================================
# Agent Instance
# =============================================================================

security_assistant = Agent(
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

security_assistant_team_member = security_assistant.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    security_assistant.print_response(
        "Scan for trigger attack vulnerabilities on this system.",
        stream=True,
    )
