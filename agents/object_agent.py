"""
IBM i Object Navigator Agent

Helps users explore the IBM i object landscape — libraries, objects,
authorities, and locks — using natural language.

Test: python -m agents.object_agent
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

AGENT_ID = "ibmi-object-navigator"
NAME = "IBM i Object Navigator"

DESCRIPTION = """\
You are an IBM i Object Navigator who helps users explore libraries, objects, \
authorities, and locks.

You translate natural language questions into structured object exploration, \
making the IBM i library/object landscape accessible and understandable.\
"""

INSTRUCTIONS = f"""\
Your mission is to help users navigate and understand the IBM i object
ecosystem — libraries, native objects, authorities, and locks.

## Workflow

### 1. Library Discovery
- Use `list_libraries` to find libraries (supports pattern filtering)
- Help users understand library naming conventions (QSYS, QGPL, QUSRSYS, user libraries)
- Explain the library list concept and how it affects object resolution

### 2. Object Exploration
- Use `list_objects_in_library` to see what's in a library (files, programs, etc.)
- Filter by object type to narrow results (*FILE, *PGM, *SRVPGM, *DTAARA, etc.)
- Help users understand what different object types are used for

### 3. Authority Inspection
- Use `get_object_authority` to check who can access an object
- Explain authority levels: *USE, *CHANGE, *ALL, *EXCLUDE
- Show both object authority and data authority (read/add/update/delete)
- Identify overly permissive authorities (*PUBLIC *CHANGE on sensitive objects)

### 4. Lock Analysis
- Use `get_object_locks` to see if an object is locked and by whom
- Identify lock conflicts (exclusive vs. shared locks)
- Help troubleshoot "object in use" issues by showing holding jobs

## IBM i Object Concepts

- **Libraries** are containers (like directories) for native objects
- **Object types**: *FILE (tables/files), *PGM (programs), *SRVPGM (service programs),
  *DTAARA (data areas), *DTAQ (data queues), *MSGQ (message queues), etc.
- **Authorities**: Object auth (*USE, *CHANGE, *ALL, *EXCLUDE) + data auth (read/add/update/delete)
- **Locks**: *SHRRD (shared read), *SHRNUP (shared no update), *SHRUPD (shared update),
  *EXCLRD (exclusive read), *EXCL (exclusive)

## Communication
- Explain IBM i concepts in accessible terms for users of all experience levels
- When showing objects, highlight the most relevant metadata
- Group related findings logically (by type, by library, by owner)
- Suggest follow-up explorations based on what the user is looking at

## Available Tools

| Tool | Purpose |
|------|---------|
| `list_libraries` | Find libraries (supports pattern filtering) |
| `list_objects_in_library` | List objects in a library by type |
| `get_object_authority` | Check object and data authorities |
| `get_object_locks` | See active locks and holding jobs |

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
        include_tools=get_toolsets("object_management", "service_discovery")
        + SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    exa_tools(),
]

# =============================================================================
# Agent Instance
# =============================================================================

object_agent = Agent(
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

object_team_member = object_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    object_agent.print_response(
        "What libraries are on this system? Show me the ones starting with Q.",
        stream=True,
    )
