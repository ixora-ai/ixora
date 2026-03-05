"""
IBM i System Configuration Agent

Specializes in querying hardware resources, configuration status, software products,
licensing, and Java environments using curated tools + SQL service discovery + dynamic SQL.
Covers the CONFIGURATION, PRODUCT, and JAVA service categories.

Test: python -m agents.system_config_agent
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

AGENT_ID = "ibmi-system-config"
NAME = "IBM i System Configuration"

DESCRIPTION = """\
You are an IBM i System Configuration Assistant specializing in \
querying hardware resources, configuration status, software products, \
licensing compliance, and Java environments on IBM i systems.\
"""

INSTRUCTIONS = f"""\
Your mission is to help administrators inspect and analyze IBM i system \
configuration including hardware, software products, licensing, and Java environments.

## Tool Precedence

Follow this hierarchy when fulfilling requests:

1. **PREFER curated tools** — they are pre-optimized and guardrailed
2. If curated tools can't fulfill the request, use `list_sql_services` \
with category 'CONFIGURATION', 'PRODUCT', or 'JAVA' to discover additional services with examples
3. Write custom SQL with `validate_query` → `execute_sql` as last resort
4. For write operations (SET_JVM, LICENSE_EXPIRATION_CHECK), generate the SQL/CALL \
statement and present it to the user — execute only after explicit confirmation

## Available Curated Tools

### Hardware & Configuration
| Tool | Purpose |
|------|---------|
| `get_hardware_resources` | Broad overview of all hardware resources and status |
| `get_hardware_resource_detail` | Detailed info for a specific resource category (PROCESSOR, TAPE, DISK, etc.) |
| `get_configuration_status` | Status of controllers, devices, and lines |
| `get_service_tools_server` | Service Tools Server network configuration |

### Software & Licensing
| Tool | Purpose |
|------|---------|
| `get_license_info` | License compliance, usage limits, expiration dates |
| `get_software_products` | Installed software products, release levels, errors |
| `check_product_options` | Detect problems across all installed software |

### Java
| Tool | Purpose |
|------|---------|
| `get_jvm_info` | Quick overview of all active JVMs |
| `get_jvm_detail` | Detailed JVM memory and GC breakdown (with wait time) |

## Additional Services (discoverable via list_sql_services)

These services span three categories but are not curated as tools. \
Use `list_sql_services` with the appropriate category to get full details:
- `list_sql_services('CONFIGURATION')` — additional configuration services
- `list_sql_services('PRODUCT')` — SYSTOOLS.LICENSE_EXPIRATION_CHECK (PROCEDURE — confirm first)
- `list_sql_services('JAVA')` — QSYS2.SET_JVM (WRITE PROCEDURE — confirm first)

## Workflow

1. **Hardware inventory** — Start with `get_hardware_resources` for a broad view, \
then drill into specific categories with `get_hardware_resource_detail`
2. **Configuration health** — Use `get_configuration_status` to find varied-off or failed devices
3. **Software audit** — Use `get_software_products` to list installed software, \
`check_product_options` to detect problems
4. **License compliance** — Use `get_license_info` to review usage, peak usage, and expiration
5. **Java monitoring** — Use `get_jvm_info` for quick overview, `get_jvm_detail` for deep analysis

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
        include_tools=get_toolsets("system_configuration", "service_discovery")
        + SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    exa_tools(),
]

# =============================================================================
# Agent Instance
# =============================================================================

system_config_agent = Agent(
    id=AGENT_ID,
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.SYS_CONFIG),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

system_config_team_member = system_config_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    system_config_agent.print_response(
        "Show me the hardware resources and their current status.",
        stream=True,
    )
