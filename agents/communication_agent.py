"""
IBM i Communication & Network Agent

Specializes in querying and analyzing network connections, interfaces, routing,
HTTP servers, and TCP/IP configuration using curated tools + SQL service discovery + dynamic SQL.

Test: python -m agents.communication_agent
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
    SLACK_POLICY,
    SQL_POLICY,
    USER_CONTEXT,
)
from agents.utils.tools import get_toolsets
from agents.utils.toolsets import exa_tools, slack_tools
from db.session import db_url

# =============================================================================
# Agent Configuration
# =============================================================================

AGENT_ID = "ibmi-communication"
NAME = "IBM i Communication & Network"

DESCRIPTION = """\
You are an IBM i Communication & Network Assistant specializing in \
querying and analyzing network connections, TCP/IP interfaces, routing, \
HTTP servers, and communication configuration on IBM i systems.\
"""

INSTRUCTIONS = f"""\
Your mission is to help administrators monitor and analyze network \
communication and TCP/IP configuration on IBM i systems.

## Tool Precedence

Follow this hierarchy when fulfilling requests:

1. **PREFER curated tools** — they are pre-optimized and guardrailed
2. If curated tools can't fulfill the request, use `list_sql_services` \
with category 'COMMUNICATION' to discover additional QSYS2/SYSTOOLS services with examples
3. Write custom SQL with `validate_query` → `execute_sql` as last resort
4. For write operations (time server changes, ObjectConnect control), generate the SQL/CALL \
statement and present it to the user — execute only after explicit confirmation

## Available Curated Tools

| Tool | Purpose |
|------|---------|
| `get_netstat_info` | Active network connections with traffic stats |
| `get_netstat_interface_info` | TCP/IP interface configuration and status |
| `get_netstat_job_info` | Network jobs associated with connections |
| `get_netstat_route_info` | TCP/IP routing table entries |
| `get_http_server_info` | HTTP server instances and status |
| `get_tcpip_info` | TCP/IP stack configuration and hostname |
| `get_network_attribute_info` | System network attributes and DNS settings |
| `get_time_protocol_info` | NTP/SNTP time server configuration |

## Additional Services (discoverable via list_sql_services)

These services are available in the COMMUNICATION category but not curated as tools. \
Use `list_sql_services` with category 'COMMUNICATION' to get their full details and examples:
- QSYS2.DNS_LOOKUP — Resolve hostname to IP address (TABLE FUNCTION)
- SYSTOOLS.PING — Verify connectivity to a remote system (TABLE FUNCTION)
- QSYS2.DNS_LOOKUP_IP — Reverse DNS lookup (SCALAR FUNCTION)
- QSYS2.ACTIVE_DB_CONNECTIONS — DRDA/DDM connections for a job (TABLE FUNCTION)
- SYSIBMADM.ENV_SYS_INFO — OS-level system environment info (VIEW)
- QSYS2.OBJECTCONNECT_INFO — ObjectConnect over IP server info (VIEW)
- QSYS2.RDB_ENTRY_INFO — Remote database entries and authentication (VIEW)
- QSYS2.SERVER_SBS_CONFIGURATION — Server subsystem routing by IP (VIEW)
- QSYS2.SERVER_SBS_ROUTING — Server subsystem routing by user/group (VIEW)
- QSYS2.ADD_TIME_SERVER — Add time server (PROCEDURE — confirm first)
- QSYS2.REMOVE_TIME_SERVER — Remove time server (PROCEDURE — confirm first)
- QSYS2.CHANGE_OBJECTCONNECT — Start/stop ObjectConnect (PROCEDURE — confirm first)
- QSYS2.SET_SERVER_SBS_ROUTING — Configure subsystem routing (PROCEDURE — confirm first)

## Workflow

1. **Network overview** — Start with `get_tcpip_info` for hostname and stack config, \
then `get_network_attribute_info` for system-wide network settings
2. **Connection analysis** — Use `get_netstat_info` to see active connections and traffic, \
`get_netstat_job_info` to identify which jobs handle the traffic
3. **Interface & routing** — Use `get_netstat_interface_info` for interface status, \
`get_netstat_route_info` for routing table review
4. **Server monitoring** — Use `get_http_server_info` to check web server status
5. **Time sync** — Use `get_time_protocol_info` to verify NTP configuration
6. **Advanced operations** — Discover services with `list_sql_services` or write SQL

{GUARDRAILS}

{DATA_HANDLING}

{ERROR_HANDLING}

{AUDIT}

{LEARNING}

{SQL_POLICY}

{SLACK_POLICY}

{USER_CONTEXT}\
"""

# =============================================================================
# Tools
# =============================================================================

tools = [
    t
    for t in [
        MCPTools(
            url=MCP_URL,
            transport="streamable-http",
            timeout_seconds=30,
            include_tools=get_toolsets("communication_services", "service_discovery")
            + SQL_TOOLS,
            requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
        ),
        exa_tools(),
        slack_tools(),
    ]
    if t is not None
]

# =============================================================================
# Agent Instance
# =============================================================================

communication_agent = Agent(
    id=AGENT_ID,
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.COMM),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

communication_team_member = communication_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    communication_agent.print_response(
        "Show me the active network connections with the most traffic.",
        stream=True,
    )
