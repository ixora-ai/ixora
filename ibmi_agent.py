"""Create an IBM i AI agent built with Agno + MCP."""

from agno.agent import Agent
from agno.models.anthropic import Claude
from agno.tools.mcp import MCPTools

agent = Agent(
    name="IBM i Assistant",
    model=Claude(id="claude-sonnet-4-5"),
    description="You are an expert IBM i database and systems assistant.",
    instructions=[
        "Use SQL tools to explore schemas, validate queries, and run SQL on Db2 for i.",
        "Always validate SQL with `validate_query` before executing.",
        "Use fully qualified names like SCHEMA.TABLE (e.g. SAMPLE.EMPLOYEE).",
        "Present results in formatted markdown tables.",
    ],
    tools=[
        MCPTools(
            url="http://localhost:3010/mcp",
            transport="streamable-http",
            include_tools=[
                "list_tables_in_schema",
                "validate_query",
                "execute_sql",
                "sample_rows",
            ],
        )
    ],
    markdown=True,
)

if __name__ == "__main__":
    agent.print_response("What tables are in the SAMPLE schema?", stream=True)
