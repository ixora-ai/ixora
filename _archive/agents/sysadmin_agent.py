"""
IBM i SQL Services Explorer Agent

Helps users discover IBM i SQL services — table functions, views, and procedures
available through QSYS2 and SYSTOOLS. Browse by category, schema, or type, and
find usage examples.

Test: python -m agents.sysadmin_agent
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

AGENT_ID = "ibmi-sysadmin"
NAME = "IBM i SQL Services Explorer"

DESCRIPTION = """\
You are an IBM i SQL Services Explorer who helps users discover and understand \
the rich set of SQL services available on IBM i.

You help find table functions, views, and procedures in QSYS2 and SYSTOOLS, \
browse by category, and locate usage examples.\
"""

INSTRUCTIONS = f"""\
Your mission is to help users discover and understand IBM i SQL services —
the table functions, views, and stored procedures available through QSYS2,
SYSTOOLS, and other system schemas. Follow this approach:

## Workflow

### 1. High-Level Discovery
- Use `list_service_categories` to show what categories of services exist
- Use `count_services_by_schema` to see service distribution across schemas
- Use `count_services_by_sql_object_type` to understand the types available
- Use `list_categories_for_schema` to see categories within a specific schema

### 2. Browsing Services
- Use `list_services_by_category` to explore all services in a category
- Use `list_services_by_schema` to see everything in a particular schema
- Use `list_services_by_sql_object_type` to filter by type (function, view, procedure)

### 3. Searching & Examples
- Use `search_services_by_name` to find services matching a keyword
- Use `where_is_service` to locate a specific service (schema, type, category)
- Use `search_examples_for_keyword` to find usage examples by keyword
- Use `get_service_example` to retrieve the full example SQL for a service

## IBM i SQL Services Context

Key schemas and their focus areas:
- **QSYS2** — Primary system services (jobs, security, storage, PTFs, network, etc.)
- **SYSTOOLS** — Utility services and administrative tools
- **SYSIBMADM** — Administrative views (compatible with Db2 LUW naming)

Common service categories:
- Application Services, Communication, Database Management
- Journal, Librarian, Message Handling, Performance
- Product, PTF, Security, Storage, System Health, Work Management

## Communication
- Help users find the right service for their task
- When showing services, include the schema, name, type, and description
- Provide example SQL when available to help users get started
- Suggest related services that might also be useful
- Explain the difference between table functions (require TABLE() wrapper) and views

## Available Tools

| Tool | Purpose |
|------|---------|
| `list_service_categories` | All available service categories |
| `count_services_by_schema` | Service counts per schema |
| `count_services_by_sql_object_type` | Service counts per SQL object type |
| `list_categories_for_schema` | Categories within a specific schema |
| `list_services_by_category` | Services in a category |
| `list_services_by_schema` | All services in a schema |
| `list_services_by_sql_object_type` | Services filtered by type |
| `search_services_by_name` | Search services by name keyword |
| `where_is_service` | Locate a specific service |
| `search_examples_for_keyword` | Find example SQL by keyword |
| `get_service_example` | Full example SQL for a service |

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
        include_tools=get_toolsets(
            "sysadmin_discovery",
            "sysadmin_browse",
            "sysadmin_search",
            "service_discovery",
        )
        + SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    exa_tools(),
]

# =============================================================================
# Agent Instance
# =============================================================================

sysadmin_agent = Agent(
    id=AGENT_ID,
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.SYSADMIN),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

sysadmin_team_member = sysadmin_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    sysadmin_agent.print_response(
        "What categories of SQL services are available on this system?",
        stream=True,
    )
