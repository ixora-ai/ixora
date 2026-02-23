"""IBM i Registry — exposes tools, models, and databases to the AgentOS /registry endpoint.

Creates a single MCPTools instance with all IBM i tools so Studio's visual
builder can discover capabilities with full metadata.
"""

from __future__ import annotations

from agno.registry import Registry
from agno.tools.mcp import MCPTools

from agents.base import DEFAULT_MODEL_ID, DEFAULT_TEAM_MODEL_ID, MCP_URL, SQL_TOOLS, get_model
from agents.utils.tools import get_toolsets
from db.session import get_postgres_db

# All toolsets to register (covers the 4 sub-team domains + shared)
_ALL_TOOLSETS: list[str] = [
    # Database
    "text2sql",
    "db_performance",
    "db_utility",
    "db_application",
    "employee_information",
    # Security
    "security_vulnerability_assessment",
    "security_audit",
    "security_remediation",
    "library_list_security",
    # Operations
    "performance",
    "ptf_management",
    "job_management",
    "system_health",
    "system_configuration",
    "spool_management",
    "storage_management",
    "backup_recovery",
    # Navigation
    "object_management",
    "ifs_operations",
    "message_queue",
    "journal_management",
    # Shared
    "service_discovery",
]


def build_ibmi_registry() -> tuple[Registry, list[MCPTools]]:
    """Build an Agno Registry populated with IBM i tools, models, and the shared database.

    Returns:
        (registry, mcp_tools) — the MCPTools list must be appended to AgentOS.mcp_tools
        so the FastAPI lifespan connects them at startup.
    """
    all_tools = get_toolsets(*_ALL_TOOLSETS) + SQL_TOOLS

    mcp = MCPTools(
        url=MCP_URL,
        transport="streamable-http",
        timeout_seconds=30,
        include_tools=all_tools,
    )
    # MCPTools hardcodes name="MCPTools" in __init__; override for Studio display
    mcp.name = "IBM i Tools"

    models = [
        get_model(DEFAULT_MODEL_ID),
        get_model(DEFAULT_TEAM_MODEL_ID),
    ]

    registry = Registry(
        name="ibmi-registry",
        description="IBM i tools, models, and databases for Agno Studio",
        tools=[mcp],
        models=models,
        dbs=[get_postgres_db()],
    )

    return registry, [mcp]
