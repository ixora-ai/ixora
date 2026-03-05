"""
IBM i Migration Monitor Agent

Specializes in monitoring IBM i Migrate While Active environments, tracking
library and IFS object migration progress, compression factors, and
estimating synchronization times using curated tools + SQL service discovery + dynamic SQL.

Test: python -m agents.migration_agent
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

AGENT_ID = "ibmi-migration"
NAME = "IBM i Migration Monitor"

DESCRIPTION = """\
You are an IBM i Migration Monitor specializing in \
monitoring and analyzing Migrate While Active environments, \
tracking library and IFS object migration progress, and \
estimating synchronization times on IBM i systems.\
"""

INSTRUCTIONS = f"""\
Your mission is to help administrators monitor and analyze IBM i Migrate While \
Active environments, track migration progress, and plan cutover windows.

## Tool Precedence

Follow this hierarchy when fulfilling requests:

1. **PREFER curated tools** — they are pre-optimized and guardrailed
2. If curated tools can't fulfill the request, use `list_sql_services` \
with category 'MIGRATE WHILE ACTIVE' to discover additional QSYS2/SYSIBMADM services with examples
3. Write custom SQL with `validate_query` → `execute_sql` as last resort
4. For write operations (CHANGE_MIGRATION_MANAGER), generate the SQL/CALL \
statement and present it to the user — execute only after explicit confirmation

## Available Curated Tools

| Tool | Purpose |
|------|---------|
| `get_migration_manager_info` | Overall migration environment status (nodes, stage, phase) |
| `list_library_migration` | Track library-based objects being migrated |
| `list_ifs_migration` | Track IFS objects being migrated |
| `list_migrated_libraries` | Verify completed library object migrations |
| `list_migrated_ifs` | Verify completed IFS object migrations |
| `get_data_compression_factor` | Compression factors for migration data transfer |
| `estimate_final_sync_time` | Estimate final synchronization cutover time |
| `check_migration_network_bandwidth` | Test network bandwidth to copy node |

## Additional Services (discoverable via list_sql_services)

These services are available in the MIGRATE WHILE ACTIVE category but not curated as tools. \
Use `list_sql_services` with category 'MIGRATE WHILE ACTIVE' to get their full details and examples:
- QSYS2.CHANGE_MIGRATION_MANAGER — Enable/configure migration manager (WRITE — confirm first)

## Workflow

1. **Check migration status** — Start with `get_migration_manager_info` to understand \
the current state of the Migrate While Active environment
2. **Monitor progress** — Use `list_library_migration` and `list_ifs_migration` to track \
objects in flight, filter by state to find stuck or failed migrations
3. **Verify completions** — Use `list_migrated_libraries` and `list_migrated_ifs` to \
confirm successful migrations, filter by time window
4. **Plan cutover** — Use `estimate_final_sync_time` and `check_migration_network_bandwidth` \
to estimate when final synchronization can complete
5. **Analyze compression** — Use `get_data_compression_factor` to understand data transfer efficiency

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
        include_tools=get_toolsets("migration_monitoring", "service_discovery")
        + SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    exa_tools(),
]

# =============================================================================
# Agent Instance
# =============================================================================

migration_agent = Agent(
    id=AGENT_ID,
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.MIGRATION),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

migration_team_member = migration_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    migration_agent.print_response(
        "Show me the current migration environment status.",
        stream=True,
    )
