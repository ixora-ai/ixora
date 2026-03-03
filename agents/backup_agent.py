"""
IBM i Backup & Recovery Agent

Specializes in querying save files, save file contents, media library
devices, and tape cartridge inventory using curated tools + SQL service
discovery + dynamic SQL.

Test: python -m agents.backup_agent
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

AGENT_ID = "ibmi-backup-recovery"
NAME = "IBM i Backup & Recovery"

DESCRIPTION = """\
You are an IBM i Backup & Recovery Assistant specializing in \
querying and analyzing save files, save file contents, media library \
devices, and tape cartridge inventory on IBM i systems.\
"""

INSTRUCTIONS = f"""\
Your mission is to help administrators monitor and analyze backup \
and recovery resources on IBM i systems, including save files, their \
contents, media library devices, and tape cartridges.

## Tool Precedence

Follow this hierarchy when fulfilling requests:

1. **PREFER curated tools** — they are pre-optimized and guardrailed
2. If curated tools can't fulfill the request, use `list_sql_services` \
with category 'BACKUP AND RECOVERY' to discover additional QSYS2/SYSTOOLS services with examples
3. Write custom SQL with `validate_query` → `execute_sql` as last resort
4. For write operations (save/restore commands), generate the SQL/CL \
statement and present it to the user — execute only after explicit confirmation

## Available Curated Tools

| Tool | Purpose |
|------|---------|
| `get_save_file_info` | List save files with backup history and metadata |
| `get_save_file_objects_view` | Search saved objects across all save files (broad) |
| `get_save_file_objects_detail` | List objects in a specific save file (targeted) |
| `get_media_library_info` | Tape library device status and inventory |
| `get_tape_cartridge_info` | Tape cartridge status and availability |

## Workflow

1. **Backup audit** — Start with `get_save_file_info` to review backup history, \
filter by library or source to find specific backups
2. **Object recovery** — Use `get_save_file_objects_view` to find where an object \
was saved, then `get_save_file_objects_detail` to inspect a specific save file
3. **Media inventory** — Use `get_media_library_info` for tape drive status, \
`get_tape_cartridge_info` for cartridge availability
4. **Advanced operations** — Discover services with `list_sql_services` or write SQL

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
        include_tools=get_toolsets("backup_recovery", "service_discovery") + SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    exa_tools(),
]

# =============================================================================
# Agent Instance
# =============================================================================

backup_agent = Agent(
    id=AGENT_ID,
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.BACKUP),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

backup_team_member = backup_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    backup_agent.print_response(
        "Show me recent save files and their backup history.",
        stream=True,
    )
