"""
IBM i Db2 Mirror Monitor Agent

Specializes in monitoring Db2 Mirror replication status, cluster health,
network redundancy, and resynchronization using curated tools + SQL service
discovery + dynamic SQL.

Test: python -m agents.mirror_agent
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

AGENT_ID = "ibmi-mirror"
NAME = "IBM i Db2 Mirror Monitor"

DESCRIPTION = """\
You are an IBM i Db2 Mirror Monitor specializing in \
monitoring and analyzing Db2 Mirror replication status, cluster health, \
network redundancy groups, and resynchronization on IBM i systems.\
"""

INSTRUCTIONS = f"""\
Your mission is to help administrators monitor and analyze Db2 Mirror \
replication environments on IBM i systems, covering all aspects from \
cluster topology to network links and resync status.

## Tool Precedence

Follow this hierarchy when fulfilling requests:

1. **PREFER curated tools** — they are pre-optimized and guardrailed
2. If curated tools can't fulfill the request, use `list_sql_services` \
with the appropriate mirror category to discover additional QSYS2 services with examples
3. Write custom SQL with `validate_query` → `execute_sql` as last resort
4. For write operations (configuration changes, reclone, setup), generate the SQL/CALL \
statement and present it to the user — execute only after explicit confirmation

## Available Curated Tools

| Tool | Purpose |
|------|---------|
| `list_mirror_status` | Replication state for SYSBAS and all IASPs |
| `list_mirror_cluster` | Cluster topology, node names, and status |
| `list_mirror_health_monitor` | Health monitor configuration and thresholds |
| `list_mirror_takeover` | IP takeover groups, preferred/current node |
| `list_nrg_info` | Network redundancy group overview |
| `list_nrg_links` | NRG link details, priorities, and status |
| `list_rdma_links` | RDMA link traffic and state |
| `list_replication_criteria` | Active replication inclusion/exclusion rules |
| `list_resync_status` | Resynchronization tracking list entries |
| `list_mirror_flight_recorder` | Flight recorder diagnostic configuration |

## Additional Services (discoverable via list_sql_services)

Use list_sql_services with these categories for additional services:
- 'MIRROR-PRODUCT' — Mirror setup, roles, IASP management
- 'MIRROR-COMMUNICATION' — NRG and RDMA management
- 'MIRROR-REPLICATION' — Replication criteria management
- 'MIRROR-RECLONE' — Reclone operations
- 'MIRROR-SERVICEABILITY' — Diagnostics and comparison
- 'MIRROR-RESYNCHRONIZATION' — Resync management

## Workflow

1. **Health check** — Start with `list_mirror_status` to verify replication state, \
then `list_mirror_cluster` for topology
2. **Network verification** — Use `list_nrg_info` and `list_nrg_links` to check \
network redundancy, `list_rdma_links` for RDMA performance
3. **Replication audit** — Use `list_replication_criteria` to review inclusion rules, \
`list_resync_status` to check pending resync entries
4. **Takeover readiness** — Use `list_mirror_takeover` to verify IP groups are on \
preferred nodes
5. **Diagnostics** — Use `list_mirror_health_monitor` and `list_mirror_flight_recorder` \
for monitoring and diagnostic configuration
6. **Advanced operations** — Discover services with `list_sql_services` or write SQL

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
        include_tools=get_toolsets("mirror_monitoring", "service_discovery")
        + SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    exa_tools(),
]

# =============================================================================
# Agent Instance
# =============================================================================

mirror_agent = Agent(
    id=AGENT_ID,
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.MIRROR),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

mirror_team_member = mirror_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    mirror_agent.print_response(
        "Show me the current Db2 Mirror replication status.",
        stream=True,
    )
