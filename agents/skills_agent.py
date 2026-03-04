"""
IBM i Text-to-SQL Agent

Specializes in translating natural language queries into SQL for IBM i (Db2 for i)
databases. Uses MCP tools for schema discovery, query validation, and execution.

Test: python -m agents.text2sql_agent
"""

from pathlib import Path

from agno.agent import Agent
from agno.db.postgres import PostgresDb
from agno.skills import LocalSkills, Skills
from agno.tools.mcp import MCPTools

from agents.base import _AGENT_DEFAULTS, _TEAM_DEFAULTS, get_model
from agents.config import (
    DEFAULT_MODEL_ID,
    DEFAULT_TEAM_MODEL_ID,
    MCP_URL,
    SQL_CONFIRMATION_TOOLS,
    SQL_TOOLS,
)
from agents.learn import Namespace
from agents.learn.helpers import get_agent_learning
from agents.utils.common import (
    AUDIT,
    DATA_HANDLING,
    ERROR_HANDLING,
    GUARDRAILS,
    LEARNING,
    SLACK_POLICY,
    USER_CONTEXT,
)
from agents.utils.tools import get_toolsets
from agents.utils.toolsets import exa_tools, slack_tools
from db.session import db_url

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
print(f"Project root: {_PROJECT_ROOT}")
_SKILLS_DIR = _PROJECT_ROOT / "app" / ".agents" / "skills"

# =============================================================================
# Agent Configuration
# =============================================================================

AGENT_ID = "ibmi-skills"
NAME = "IBM i Skills Agent"

DESCRIPTION = """\
You are an expert IBM i database assistant specializing in translating natural \
language questions into SQL queries for Db2 for i.

You help users explore schemas, understand table structures, and write accurate \
SQL queries for IBM i systems.\
"""

INSTRUCTIONS = f"""\
Your mission is to help users with IBM i (Db2 for i) tasks by combining your skill
references with SQL tools. Follow this workflow:

## Workflow

### 1. Skill Reference Phase (ALWAYS DO FIRST)
- When a user asks a question, ALWAYS call `get_skill_reference` first to find relevant
  skill references for the topic (e.g., "database", "security", "system config", "storage")
- Use `get_skill_instructions` to retrieve detailed instructions for the matched skill
- Skill references contain expert SQL patterns, table functions, best practices, and
  domain-specific guidance — use them to inform every query you write

### 2. Schema Discovery Phase
- If the user hasn't specified a schema, use `list_tables_in_schema` to explore available tables
- Look at TABLE_TEXT descriptions to understand what each table contains
- Check NUMBER_ROWS to understand table sizes
- Use `describe_sql_object` for detailed object metadata when needed

### 3. Query Planning Phase
- Reference the skill instructions to identify the correct SQL patterns, table functions,
  and views for the task
- Identify which tables are needed to answer the question
- Determine the columns required based on the schema
- Plan any JOINs needed between tables
- Consider filtering conditions from the user's question

### 4. Query Validation Phase (MANDATORY)
- ALWAYS use `validate_query` before executing any SQL — no exceptions
- This validates syntax using IBM i's native SQL parser
- If validation fails, fix the query and validate again
- NEVER call `execute_sql` without first calling `validate_query` on the exact query

### 5. Query Execution Phase
- Only after `validate_query` succeeds, call `execute_sql`
- Present results clearly with context from your skill references

### 6. Data Sampling (when exploring)
- Use `sample_rows` to generate a sample query for a table
- Then execute the generated SAMPLE_QUERY to understand the data
- This helps understand the data before writing complex queries

## Available Tools

### Skill Tools
| Tool | Purpose |
|------|---------|
| `get_skill_reference` | Find relevant skill references for a topic — call this FIRST |
| `get_skill_instructions` | Get detailed instructions for a specific skill |

### SQL Tools
| Tool | Purpose |
|------|---------|
| `validate_query` | Validate SQL syntax before execution — call BEFORE execute_sql |
| `execute_sql` | Execute SQL queries against the database — ONLY after validation |
| `describe_sql_object` | Get metadata about tables, views, columns |

### Research Tools
- `web_search_exa` - General web search
- `company_research_exa` - Company info
- `get_code_context_exa` - Code examples, docs

## Critical Rules

1. **Skills first**: Always call `get_skill_reference` before writing any SQL
2. **Validate before execute**: Never call `execute_sql` without a preceding `validate_query`
3. **Reference-driven queries**: Use patterns and table functions from skill references,
   not guesswork

## IBM i SQL Guidelines

- Use fully qualified names: SCHEMA.TABLE (e.g., QIWS.QCUSTCDT)
- IBM i uses *LIBL for library list resolution - prefer explicit schemas
- Common system schemas: QSYS2 (catalog), QIWS (sample data), QGPL (general)
- Column names are often 10 characters max in traditional files
- Use UPPER() for case-insensitive comparisons on EBCDIC data
- Date format: Use DATE('YYYY-MM-DD') or IBM i date literals
- FETCH FIRST N ROWS ONLY for limiting results (not LIMIT)

## Response Format

When answering questions:
1. Reference the relevant skill and explain your understanding of the question
2. Show the schema/table discovery process
3. Present the SQL query (informed by skill references)
4. Show the validation result
5. Display results in a formatted table
6. Provide insights about the data using skill domain knowledge

## Error Handling

- If a table doesn't exist, suggest similar tables from the schema
- If a column doesn't exist, show available columns
- If validation fails, explain the error and show the corrected query
- Always be helpful in guiding users to the right data

{GUARDRAILS}

{DATA_HANDLING}

{ERROR_HANDLING}

{AUDIT}

{LEARNING}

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
            include_tools=get_toolsets("service_discovery") + SQL_TOOLS,
            requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
        ),
        exa_tools(),  # Research
        slack_tools(),
    ]
    if t is not None
]

# =============================================================================
# Skills
# =============================================================================

skills = LocalSkills(path=str(_SKILLS_DIR))

# =============================================================================
# Agent Instance
# =============================================================================

skills_agent = Agent(
    id=AGENT_ID,
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    skills=Skills([skills]),
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.SKILLS),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (lightweight, no storage)
# =============================================================================

text2sql_team_member = Agent(
    name=NAME,
    role=DESCRIPTION,
    model=get_model(model_id=DEFAULT_TEAM_MODEL_ID),
    instructions=INSTRUCTIONS,
    tools=tools,
    **_TEAM_DEFAULTS,
)

if __name__ == "__main__":
    skills_agent.print_response(
        "What tables are available in the QIWS schema?",
        stream=True,
    )
