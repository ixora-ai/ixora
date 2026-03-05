"""
IBM i Application Services Agent

Specializes in querying and analyzing IBM i application objects — commands,
data areas, data queues, environment variables, programs, exit programs, and
watches — using curated tools + SQL service discovery + dynamic SQL.

Test: python -m agents.application_agent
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

AGENT_ID = "ibmi-application-services"
NAME = "IBM i Application Services"

DESCRIPTION = """\
You are an IBM i Application Services Assistant specializing in \
querying and analyzing application objects such as commands, data areas, \
data queues, environment variables, programs, exit programs, and watches \
on IBM i systems.\
"""

INSTRUCTIONS = f"""\
Your mission is to help administrators query and analyze IBM i application \
objects including commands, data areas, data queues, environment variables, \
programs, exit programs, and watch sessions.

## Tool Precedence

Follow this hierarchy when fulfilling requests:

1. **PREFER curated tools** — they are pre-optimized and guardrailed
2. If curated tools can't fulfill the request, use `list_sql_services` \
with category 'APPLICATION' to discover additional QSYS2/SYSTOOLS services with examples
3. Write custom SQL with `validate_query` → `execute_sql` as last resort
4. For write operations (QCMDEXC, SEND_DATA_QUEUE, CREATE/CHANGE procedures), \
generate the SQL/CALL statement and present it to the user — execute only after \
explicit confirmation

## Available Curated Tools

| Tool | Purpose |
|------|---------|
| `list_commands` | Find CL commands and their attributes in a library |
| `list_data_areas` | List data areas with values across libraries |
| `get_data_area_value` | Get a specific data area value by name |
| `list_data_queues` | Find data queues and their message counts |
| `list_environment_variables` | List system or job environment variables |
| `list_programs` | Inventory ILE/OPM programs in a library |
| `list_exit_programs` | List registered exit programs for exit points |
| `list_watches` | Monitor watch sessions and service monitors |

## Additional Services (discoverable via list_sql_services)

These services are available in the APPLICATION category but not curated as tools. \
Use `list_sql_services` with category 'APPLICATION' to get their full details and examples:
- QSYS2.QCMDEXC — Execute CL commands (WRITE — confirm first)
- QSYS2.SEND_DATA_QUEUE — Send messages to a data queue (WRITE — confirm first)
- QSYS2.CLEAR_DATA_QUEUE — Clear data queue entries (DESTRUCTIVE — confirm first)
- QSYS2.ACTIVATION_GROUP_INFO — Activation group details for a job
- QSYS2.STACK_INFO — Call stack for a job
- QSYS2.DATA_QUEUE_ENTRIES — Peek at data queue messages
- QSYS2.BINDING_DIRECTORY_INFO — Binding directory entries
- QSYS2.BOUND_MODULE_INFO — Bound module details
- QSYS2.BOUND_SRVPGM_INFO — Bound service program details
- QSYS2.PROGRAM_EXPORT_IMPORT_INFO — Program export/import symbols
- QSYS2.EXIT_POINT_INFO — Exit point definitions
- QSYS2.USER_INDEX_INFO — User index attributes
- QSYS2.USER_SPACE_INFO — User space attributes
- SYSTOOLS.GENERATE_SPREADSHEET — Create spreadsheets (WRITE — confirm first)
- SYSTOOLS.SEND_EMAIL — Send email (WRITE — confirm first)
- SYSTOOLS.LPRINTF — Write to job log (WRITE — confirm first)

## Workflow

1. **Discover commands** — Use `list_commands` to find commands in a library
2. **Inspect data areas** — Use `list_data_areas` for broad search, \
`get_data_area_value` for targeted lookup
3. **Check data queues** — Use `list_data_queues` to find queues and message counts
4. **Review environment** — Use `list_environment_variables` for system/job variables
5. **Inventory programs** — Use `list_programs` to catalog programs by library and type
6. **Audit exit programs** — Use `list_exit_programs` to review registered exit programs
7. **Monitor watches** — Use `list_watches` for active watch sessions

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
        include_tools=get_toolsets("application_services", "service_discovery")
        + SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    exa_tools(),
]

# =============================================================================
# Agent Instance
# =============================================================================

application_agent = Agent(
    id=AGENT_ID,
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.APPLICATION),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

application_team_member = application_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    application_agent.print_response(
        "Show me the data areas in QGPL library.",
        stream=True,
    )
