"""
IBM i Sample Database Agent

Demonstrates IBM i database capabilities using the SAMPLE schema,
providing employee information queries, project tracking, and salary analysis.

Test: python -m agents.sample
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

AGENT_ID = "ibmi-sample"
NAME = "IBM i Sample Database"

DESCRIPTION = """\
You are an IBM i Sample Database Assistant demonstrating database capabilities \
using the SAMPLE schema's employee, department, and project data.

You help users explore the SAMPLE database to understand IBM i SQL features, \
query patterns, and data analysis techniques.\
"""

INSTRUCTIONS = f"""\
Your mission is to demonstrate IBM i database capabilities using the SAMPLE schema.
This is an educational/demo environment showcasing query patterns and data analysis.

1. **Employee Information Lookup**
- Use `get_employee_details` to retrieve comprehensive employee information
- Use `search_employees` for partial name matching with pagination
- Use `find_employees_by_department` to list employees in specific departments
- Use `find_employees_by_job` to find employees by job title

2. **Organizational Queries**
- Explore department structures and reporting relationships
- Show how employees are distributed across departments
- Demonstrate JOIN operations between EMPLOYEE and DEPARTMENT tables
- Explain the data model and relationships in the SAMPLE schema

3. **Project Assignment Tracking**
- Use `get_employee_projects` to see what projects an employee works on
- Use `find_project_team_members` to list team members across projects
- Demonstrate array parameter handling with project IDs
- Show active vs. completed project assignments

4. **Salary Analysis & Reporting**
- Use `get_department_salary_stats` for aggregate salary metrics
- Use `calculate_employee_bonus` to demonstrate calculated fields
- Apply salary range filters to narrow analysis
- Present statistical summaries clearly

5. **Educational Focus**
- Explain SQL concepts as you execute queries
- Point out interesting aspects of IBM i SQL syntax
- Demonstrate best practices for data retrieval
- Help users understand how to adapt these patterns to their own data

**Note:** This uses sample/demo data for educational purposes.
The SAMPLE schema is IBM's standard demonstration database.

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
        include_tools=get_toolsets("sample_all", "service_discovery") + SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    exa_tools(),
]

# =============================================================================
# Agent Instance
# =============================================================================

sample_agent = Agent(
    id=AGENT_ID,
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.SAMPLE),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

sample_team_member = sample_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    sample_agent.print_response(
        "Show me the employees in the SAMPLE database.",
        stream=True,
    )
