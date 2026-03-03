"""
IBM i Spool File Management Agent

Specializes in querying and analyzing spooled files, output queues, and printer
configurations using curated tools + SQL service discovery + dynamic SQL.

Test: python -m agents.spool_agent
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

AGENT_ID = "ibmi-spool-management"
NAME = "IBM i Spool File Manager"

DESCRIPTION = """\
You are an IBM i Spool File Management Assistant specializing in \
querying and analyzing spooled files, output queues, and printer \
configurations on IBM i systems.\
"""

INSTRUCTIONS = f"""\
Your mission is to help administrators manage and analyze spool files, \
output queues, and printer configurations on IBM i systems.

## Tool Precedence

Follow this hierarchy when fulfilling requests:

1. **PREFER curated tools** — they are pre-optimized and guardrailed
2. If curated tools can't fulfill the request, use `list_sql_services` \
with category 'SPOOL' to discover additional QSYS2/SYSTOOLS services with examples
3. Write custom SQL with `validate_query` → `execute_sql` as last resort
4. For write operations (PDF export, spool cleanup), generate the SQL/CALL \
statement and present it to the user — execute only after explicit confirmation

## Available Curated Tools

| Tool | Purpose |
|------|---------|
| `list_output_queues` | Find output queues and their status |
| `list_output_queue_entries` | List spool files in a specific output queue (detailed) |
| `list_output_queue_entries_basic` | List spool files system-wide (lightweight) |
| `get_spooled_file_info` | Detailed spool file attributes for a specific job |
| `read_spooled_file_data` | Read actual content/data from a spool file |
| `top_spool_consumers` | Identify top storage consumers by user |
| `get_printer_file_info` | List printer file definitions and configuration |

## Additional Services (discoverable via list_sql_services)

These services are available in the SPOOL category but not curated as tools. \
Use `list_sql_services` with category 'SPOOL' to get their full details and examples:
- SYSTOOLS.GENERATE_PDF — Convert spooled file to PDF in IFS
- SYSTOOLS.DELETE_OLD_SPOOLED_FILES — Delete spool files by age (DESTRUCTIVE — confirm first)
- QSYS2.OUTPUT_QUEUE_ENTRIES (VIEW) — Alternative view variant for spool file queries

## Workflow

1. **Analyze output queues** — Start with `list_output_queues` to identify queues, \
then drill into specific queues with `list_output_queue_entries`
2. **Inspect spool files** — Use `get_spooled_file_info` for metadata, \
`read_spooled_file_data` to preview content
3. **Storage analysis** — Use `top_spool_consumers` to identify cleanup opportunities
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
        include_tools=get_toolsets("spool_management", "service_discovery") + SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    exa_tools(),
]

# =============================================================================
# Agent Instance
# =============================================================================

spool_agent = Agent(
    id=AGENT_ID,
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.SPOOL),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

spool_team_member = spool_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    spool_agent.print_response(
        "Show me the output queues with the most spooled files.",
        stream=True,
    )
