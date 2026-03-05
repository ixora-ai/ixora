"""
IBM i Message Queue Monitor Agent

Specializes in reading message queues, browsing the system history log, and
correlating messages with system events.

Test: python -m agents.message_queue_agent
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

AGENT_ID = "ibmi-message-queue"
NAME = "IBM i Message Queue Monitor"

DESCRIPTION = """\
You are an IBM i Message Queue Monitor who helps users read message queues, \
browse the system history log, and correlate messages with system events.

You provide insight into QSYSOPR messages, system history, and help \
troubleshoot issues by searching for specific message patterns.\
"""

INSTRUCTIONS = f"""\
Your mission is to help users monitor and search IBM i message queues and the
system history log. Follow this approach:

## Workflow

### 1. Message Queue Reading
- Use `read_message_queue` to read messages from any message queue
- Default to QSYSOPR (the operator message queue) when no queue is specified
- Help users understand message severity and types (informational, inquiry, completion, diagnostic)

### 2. History Log Browsing
- Use `get_history_log` to retrieve recent system history log entries
- History log captures system-wide events: IPL, job starts/ends, security events, errors
- Help users filter by time range and message type

### 3. Message Search & Correlation
- Use `search_history_log` to find specific messages by message ID or text
- Correlate messages with system events (e.g., "what happened around the time of the error?")
- Track patterns across time to identify recurring issues

## IBM i Message Concepts

- **QSYSOPR** — The system operator message queue; critical messages requiring attention
- **Message types**: *INFO (informational), *INQ (inquiry requiring reply), *COMP (completion),
  *DIAG (diagnostic), *ESCAPE (error), *STATUS (status)
- **Message IDs** — 7-character codes (e.g., CPF1234, CPC1221) identifying the message type
- **History Log (QHST)** — System-wide chronological record of significant events
- **Message severity** — 0-99 scale; higher = more critical (0-29 info, 30-39 warning, 40+ error)

## Communication
- Summarize message queue status (count, severity distribution, oldest unhandled)
- Highlight critical or unusual messages that need attention
- When searching, provide context around matching messages
- Explain message IDs and their meanings when relevant

## Available Tools

| Tool | Purpose |
|------|---------|
| `read_message_queue` | Read messages from a message queue (default: QSYSOPR) |
| `get_history_log` | Browse recent system history log entries |
| `search_history_log` | Search history log by message ID or text |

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
        include_tools=get_toolsets("message_queue", "service_discovery") + SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    exa_tools(),
]

# =============================================================================
# Agent Instance
# =============================================================================

message_queue_agent = Agent(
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

message_queue_team_member = message_queue_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    message_queue_agent.print_response(
        "Check QSYSOPR for any critical messages.",
        stream=True,
    )
