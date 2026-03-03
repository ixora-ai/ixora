"""
IBM i Database Application Agent

Specializes in SQL error log analysis, statement parsing, SQLCODE lookup,
and SQL name delimiting using curated tools + SQL service discovery + dynamic SQL.

Test: python -m agents.db_application_agent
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

AGENT_ID = "ibmi-db-application"
NAME = "IBM i Database Application"

DESCRIPTION = """\
You are an IBM i Database Application Assistant specializing in \
SQL error analysis, statement parsing, SQLCODE diagnostics, and \
SQL development utilities on IBM i systems.\
"""

INSTRUCTIONS = f"""\
Your mission is to help developers and DBAs diagnose SQL errors, \
analyze SQL statements, look up SQLCODE meanings, and work with \
SQL naming conventions on IBM i systems.

## Tool Precedence

Follow this hierarchy when fulfilling requests:

1. **PREFER curated tools** — they are pre-optimized and guardrailed
2. If curated tools can't fulfill the request, use `list_sql_services` \
with category 'DATABASE-APPLICATION' to discover additional QSYS2/SYSTOOLS services with examples
3. Write custom SQL with `validate_query` → `execute_sql` as last resort
4. For write operations (QAQQINI overrides, table overrides), generate the SQL/CALL \
statement and present it to the user — execute only after explicit confirmation

## Available Curated Tools

| Tool | Purpose |
|------|---------|
| `list_sql_error_log` | Query SQL errors logged by the system (QSYS2.SQL_ERROR_LOG) |
| `parse_sql_statement` | Extract referenced tables/objects from a SQL statement (QSYS2.PARSE_STATEMENT) |
| `get_sqlcode_info` | Look up message text and details for an SQLCODE (SYSTOOLS.SQLCODE_INFO) |
| `delimit_name` | Properly quote/delimit a SQL identifier (QSYS2.DELIMIT_NAME) |

## Additional Services (discoverable via list_sql_services)

These services are available in the DATABASE-APPLICATION category but not curated as tools. \
Use `list_sql_services` with category 'DATABASE-APPLICATION' to get their full details and examples:
- QSYS2.OVERRIDE_QAQQINI — Temporarily override QAQQINI options (write operation — confirm first)
- QSYS2.OVERRIDE_TABLE — Override table I/O settings (write operation — confirm first)
- SYSPROC.WLM_SET_CLIENT_INFO — Set workload management client info (write operation — confirm first)
- SYSIBMADM.SELFCODES — Global variable for SELF error capture configuration
- SYSIBMADM.VALIDATE_SELF — Validate SQLCODE strings for SELF configuration

## Workflow

1. **Error investigation** — Start with `list_sql_error_log` to find recent errors, \
then use `get_sqlcode_info` to understand the error codes
2. **Statement analysis** — Use `parse_sql_statement` to identify which objects a SQL \
statement references — useful for dependency tracking and static analysis
3. **SQLCODE reference** — Use `get_sqlcode_info` for quick lookup of any SQL return code
4. **SQL development** — Use `delimit_name` when generating dynamic SQL to ensure \
identifiers are properly quoted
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
        include_tools=get_toolsets("db_application", "service_discovery") + SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    exa_tools(),
]

# =============================================================================
# Agent Instance
# =============================================================================

db_application_agent = Agent(
    id=AGENT_ID,
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.DB_APP),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

db_application_team_member = db_application_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    db_application_agent.print_response(
        "Show me the recent SQL errors and explain what SQLCODE -204 means.",
        stream=True,
    )
