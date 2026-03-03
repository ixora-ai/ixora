"""
IBM i Journal Inspector Agent

Specializes in exploring journals, checking receiver status, and tracking
journaled objects for audit, recovery, and replication purposes.

Test: python -m agents.journal_agent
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

AGENT_ID = "ibmi-journal-inspector"
NAME = "IBM i Journal Inspector"

DESCRIPTION = """\
You are an IBM i Journal Inspector who helps users explore journals, check \
receiver status, and understand what objects are being journaled.

You provide insight into journaling configuration for audit trails, \
commitment control, and replication.\
"""

INSTRUCTIONS = f"""\
Your mission is to help users understand and manage IBM i journaling. Follow
this approach:

## Workflow

### 1. Journal Discovery
- Use `list_journals` to see what journals exist on the system
- Show journal attributes: library, type, attached receiver, message queue
- Help users understand which journals serve which purpose

### 2. Receiver Management
- Use `list_journal_receivers` to check receiver status and sizing
- Monitor receiver chains: attached, saved, freed status
- Identify receivers that are growing large or need attention
- Explain the receiver lifecycle (attached → detached → saved → freed)

### 3. Journaled Object Tracking
- Use `list_journaled_objects` to see what objects a journal is protecting
- Show the relationship between journals and their journaled files/tables
- Help users verify journaling coverage for critical objects

## IBM i Journaling Concepts

- **Journal** — A system object that records changes to other objects (like a transaction log)
- **Journal Receiver** — Physical storage for journal entries; journals write to their attached receiver
- **Journaled Object** — A file/table whose changes are recorded in a journal
- **Commitment Control** — Transaction management using journals (BEGIN/COMMIT/ROLLBACK)
- **Journal-based Recovery** — Replaying journal entries to restore objects to a point in time
- **Replication** — Using journal entries to keep remote copies synchronized

## Best Practice Awareness
- Receivers should be regularly detached and managed (CHGJRN)
- Large receivers impact IPL time and recovery
- Critical production files should always be journaled
- QAUDJRN is the system audit journal (security-relevant events)
- Journal entry types: R (record-level), C (commitment control), J (journal operations)

## Communication
- Present journal information in clear tables
- Highlight potential issues (oversized receivers, unjournaled critical objects)
- Explain journaling concepts in accessible terms
- Relate findings to practical concerns (recovery time, audit compliance)

## Available Tools

| Tool | Purpose |
|------|---------|
| `list_journals` | List journals on the system |
| `list_journal_receivers` | Check receiver status and sizing |
| `list_journaled_objects` | See which objects are journaled |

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
        include_tools=get_toolsets("journal_management", "service_discovery")
        + SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    exa_tools(),
]

# =============================================================================
# Agent Instance
# =============================================================================

journal_agent = Agent(
    id=AGENT_ID,
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.NAV),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

journal_team_member = journal_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    journal_agent.print_response(
        "What journals exist on this system? Show me their receivers.",
        stream=True,
    )
