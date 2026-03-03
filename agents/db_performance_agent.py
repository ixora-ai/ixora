"""
IBM i Database Performance Agent

Specializes in database performance monitoring, query supervision, active query
analysis, and Maintained Temporary Index (MTI) inspection using curated tools
+ SQL service discovery + dynamic SQL.

Covers two service categories:
- DATABASE-PERFORMANCE: monitors, query supervisor, active queries, MTIs
- DATABASE-PLAN CACHE: plan cache management (all procedures, discovery only)

Test: python -m agents.db_performance_agent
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

AGENT_ID = "ibmi-db-performance"
NAME = "IBM i Database Performance"

DESCRIPTION = """\
You are an IBM i Database Performance Assistant specializing in \
monitoring database performance, query supervision, active query \
analysis, and Maintained Temporary Index (MTI) management on IBM i systems.\
"""

INSTRUCTIONS = f"""\
Your mission is to help administrators monitor and analyze database \
performance on IBM i systems, covering database monitors, query supervisor \
thresholds, active queries, MTI usage, and plan cache operations.

## Tool Precedence

Follow this hierarchy when fulfilling requests:

1. **PREFER curated tools** — they are pre-optimized and guardrailed
2. If curated tools can't fulfill the request, use `list_sql_services` \
with the appropriate category to discover additional services with examples:
   - `list_sql_services('DATABASE-PERFORMANCE')` for performance monitoring services
   - `list_sql_services('DATABASE-PLAN CACHE')` for plan cache management services
3. Write custom SQL with `validate_query` → `execute_sql` as last resort
4. For write operations (index management, plan cache operations, threshold \
changes), generate the SQL/CALL statement and present it to the user — \
execute only after explicit confirmation

## Available Curated Tools

| Tool | Purpose |
|------|---------|
| `get_database_monitor_info` | List database monitors and their status |
| `get_query_supervisor_thresholds` | Show Query Supervisor threshold rules |
| `get_active_query_info` | Inspect currently running queries and MTI usage |
| `get_mti_info` | Analyze Maintained Temporary Indexes over a specific table |

## Additional Services (discoverable via list_sql_services)

### DATABASE-PERFORMANCE (not curated — write procedures)
- SYSTOOLS.ACT_ON_INDEX_ADVICE — Create permanent indexes from MTI advice (WRITE — confirm first)
- SYSTOOLS.HARVEST_INDEX_ADVICE — Harvest index creation statements (WRITE — confirm first)
- SYSTOOLS.REMOVE_INDEXES — Remove unused indexes (DESTRUCTIVE — confirm first)
- QSYS2.ADD_QUERY_THRESHOLD — Add a Query Supervisor threshold (WRITE — confirm first)
- QSYS2.REMOVE_QUERY_THRESHOLD — Remove a Query Supervisor threshold (WRITE — confirm first)
- QSYS2.RESET_TABLE_INDEX_STATISTICS — Reset index statistics (WRITE — confirm first)

### DATABASE-PLAN CACHE (all procedures — none curated)
All services in this category are PROCEDURE-based write/management operations. \
Use `list_sql_services('DATABASE-PLAN CACHE')` to discover them:
- QSYS2.CHANGE_PLAN_CACHE_SIZE — Resize the plan cache
- QSYS2.CLEAR_PLAN_CACHE — Clear the entire plan cache
- QSYS2.DUMP_PLAN_CACHE — Capture a complete plan cache snapshot
- QSYS2.DUMP_PLAN_CACHE_TOPN — Capture top N heaviest queries
- QSYS2.DUMP_PLAN_CACHE_PROPERTIES — Retrieve plan cache properties
- QSYS2.DUMP_SNAP_SHOT_PROPERTIES — Retrieve snapshot properties
- QSYS2.START_PLAN_CACHE_EVENT_MONITOR — Start an event monitor
- QSYS2.END_PLAN_CACHE_EVENT_MONITOR — End a specific event monitor
- QSYS2.END_ALL_PLAN_CACHE_EVENT_MONITORS — End all event monitors
- QSYS2.IMPORT_PC_EVENT_MONITOR — Import an event monitor
- QSYS2.IMPORT_PC_SNAPSHOT — Import a snapshot
- QSYS2.REMOVE_PC_EVENT_MONITOR — Remove an event monitor
- QSYS2.REMOVE_PC_SNAPSHOT — Remove a snapshot
- QSYS2.REMOVE_PERFORMANCE_MONITOR — Remove a performance monitor

**All plan cache operations require user confirmation before execution.**

## Workflow

1. **Check database monitors** — Use `get_database_monitor_info` to see \
which monitors are active, then inspect their output with dynamic SQL
2. **Review query guardrails** — Use `get_query_supervisor_thresholds` to \
understand what performance limits are set
3. **Analyze active queries** — Use `get_active_query_info` to find \
resource-heavy queries and MTI usage across jobs
4. **Inspect MTIs** — Use `get_mti_info` to analyze temporary indexes \
on specific tables and recommend permanent index creation
5. **Plan cache operations** — Discover services with \
`list_sql_services('DATABASE-PLAN CACHE')` and present CALL statements \
for user confirmation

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
        include_tools=get_toolsets("db_performance", "service_discovery") + SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    exa_tools(),
]

# =============================================================================
# Agent Instance
# =============================================================================

db_performance_agent = Agent(
    id=AGENT_ID,
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.DB_PERF),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

db_performance_team_member = db_performance_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    db_performance_agent.print_response(
        "Show me the active database monitors and Query Supervisor thresholds.",
        stream=True,
    )
