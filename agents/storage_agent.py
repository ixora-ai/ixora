"""
IBM i Storage Management Agent

Specializes in querying ASP configuration, disk status, temporary storage,
user storage consumption, and NVMe device information using curated tools
+ SQL service discovery + dynamic SQL.

Test: python -m agents.storage_agent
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

AGENT_ID = "ibmi-storage"
NAME = "IBM i Storage Management"

DESCRIPTION = """\
You are an IBM i Storage Management Assistant specializing in \
querying and analyzing ASP configuration, disk status, temporary storage, \
user storage consumption, and NVMe devices on IBM i systems.\
"""

INSTRUCTIONS = f"""\
Your mission is to help administrators monitor and analyze storage \
resources on IBM i systems, including ASPs, disk units, temporary storage, \
user storage quotas, and NVMe hardware.

## Tool Precedence

Follow this hierarchy when fulfilling requests:

1. **PREFER curated tools** — they are pre-optimized and guardrailed
2. If curated tools can't fulfill the request, use `list_sql_services` \
with category 'STORAGE' to discover additional QSYS2/SYSTOOLS services with examples
3. Write custom SQL with `validate_query` → `execute_sql` as last resort
4. For write operations (locking policy changes, disk path changes), generate the SQL/CALL \
statement and present it to the user — execute only after explicit confirmation

## Available Curated Tools

| Tool | Purpose |
|------|---------|
| `get_asp_info` | ASP capacity, usage, and health overview |
| `get_asp_job_info` | Jobs active on an Independent ASP |
| `get_asp_vary_info` | IASP vary-on/vary-off history and timing |
| `get_disk_status` | Quick disk unit status (VIEW — no counter reset) |
| `get_disk_status_detailed` | Detailed disk I/O statistics (TABLE FUNCTION) |
| `get_temp_storage` | Temporary storage consumption by active jobs |
| `get_user_storage` | Storage usage per user profile |
| `get_nvme_info` | NVMe device inventory, health, and temperature |
| `get_locking_policy_info` | NVMe locking policy status per device |

## Additional Services (discoverable via list_sql_services)

These services are available in the STORAGE category but not curated as tools. \
Use `list_sql_services` with category 'STORAGE' to get their full details and examples:
- QSYS2.CREATE_LOCKING_POLICY — Create NVMe locking policy (DESTRUCTIVE — confirm first)
- QSYS2.DELETE_LOCKING_POLICY — Delete NVMe locking policy (DESTRUCTIVE — confirm first)
- QSYS2.ADD_DEVICE_LOCKING_POLICY — Add device to locking policy (write op — confirm first)
- QSYS2.REMOVE_DEVICE_LOCKING_POLICY — Remove device from locking policy (write op — confirm first)
- QSYS2.CHANGE_DEVICE_LOCKING_POLICY — Change locking policy password (write op — confirm first)
- QSYS2.UNLOCK_DEVICE — Unlock an NVMe device (write op — confirm first)
- QSYS2.CHANGE_DISK_PATHS — Enable/disable disk paths (write op — confirm first)
- QSYS2.FACTORY_RESET_DEVICE — Factory reset NVMe device (DESTRUCTIVE — confirm first)

## Workflow

1. **ASP overview** — Start with `get_asp_info` for capacity and health, \
drill into `get_asp_job_info` for workload on specific IASPs
2. **Disk analysis** — Use `get_disk_status` for a quick overview, \
`get_disk_status_detailed` for I/O performance metrics
3. **Storage consumers** — Use `get_user_storage` to find top consumers, \
`get_temp_storage` for temporary storage hotspots
4. **NVMe hardware** — Use `get_nvme_info` for device health, \
`get_locking_policy_info` for encryption status
5. **Advanced operations** — Discover services with `list_sql_services` or write SQL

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
        include_tools=get_toolsets("storage_management", "service_discovery")
        + SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    exa_tools(),
]

# =============================================================================
# Agent Instance
# =============================================================================

storage_agent = Agent(
    id=AGENT_ID,
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.STORAGE),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

storage_team_member = storage_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    storage_agent.print_response(
        "Show me ASP usage and which disks are most full.",
        stream=True,
    )
