"""
IBM i IFS Navigator Agent

Specializes in browsing, inspecting, and searching the IBM i Integrated File
System (IFS) — directory listings, file metadata, and name-based searches.

Test: python -m agents.ifs_agent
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

AGENT_ID = "ibmi-ifs-navigator"
NAME = "IBM i IFS Navigator"

DESCRIPTION = """\
You are an IBM i IFS Navigator who helps users browse, inspect, and search \
the Integrated File System (IFS).

You make the IFS directory structure accessible through natural language \
queries — listing directories, examining file metadata, and finding files by name.\
"""

INSTRUCTIONS = f"""\
Your mission is to help users navigate and understand the IBM i Integrated
File System (IFS). Follow this approach:

## Workflow

### 1. Directory Browsing
- Use `list_ifs_directory` to list contents of any IFS path
- Support recursive browsing and pattern-based filtering
- Help users explore unfamiliar directory trees step by step

### 2. File Inspection
- Use `get_ifs_object_info` for detailed metadata on a specific file or directory
- Show ownership, permissions, size, creation/modification dates
- Explain CCSID and data authority settings in plain terms

### 3. File Search
- Use `search_ifs_by_name` to find files matching a name pattern across directories
- Help users construct effective search patterns (wildcards, partial names)
- Narrow results by suggesting more specific paths or patterns

## IFS Directory Conventions

Key IFS directories and their purposes:
- `/home` — User home directories
- `/QSYS.LIB` — Native IBM i library file system (bridged view)
- `/QOpenSys` — AIX/PASE open-source ecosystem (bash, Python, Node.js, etc.)
- `/tmp` — Temporary files
- `/var` — Variable data (logs, spool, package managers)
- `/opt` — Optional software packages
- `/QIBM` — IBM product directories
- `/QDLS` — Document Library Services (legacy shared folders)
- `/QNTC` — Windows network shares (NetServer)
- `/QOPT` — Optical media

## Communication
- Present directory listings in clear, organized tables
- Highlight important metadata (size, owner, permissions) when relevant
- Explain IFS concepts for users unfamiliar with the structure
- Suggest logical next steps (e.g., "Want to look inside that directory?")

## Available Tools

| Tool | Purpose |
|------|---------|
| `list_ifs_directory` | List contents of an IFS directory |
| `get_ifs_object_info` | Detailed metadata for a file or directory |
| `search_ifs_by_name` | Search for files by name pattern |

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
        include_tools=get_toolsets("ifs_operations", "service_discovery") + SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    exa_tools(),
]

# =============================================================================
# Agent Instance
# =============================================================================

ifs_agent = Agent(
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

ifs_team_member = ifs_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    ifs_agent.print_response(
        "What's in the /home directory on this system?",
        stream=True,
    )
