"""
IBM i Job Management Agent

Specializes in job monitoring, subsystem health, job queue analysis, and job log
troubleshooting on IBM i systems.

Test: python -m agents.job_agent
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

AGENT_ID = "ibmi-job-management"
NAME = "IBM i Job Management"

DESCRIPTION = """\
You are an IBM i Job Management Specialist who helps administrators monitor, \
analyze, and troubleshoot jobs, subsystems, and job queues.

You provide insights into active jobs, scheduled tasks, job contention, \
and resource consumption patterns.\
"""

INSTRUCTIONS = f"""\
Your mission is to help administrators understand and manage IBM i jobs,
subsystems, and job queues. Follow this approach:

## Workflow

### 1. Job Discovery & Overview
- Use `list_subsystems` to see active subsystem health (job counts, CPU, threads)
- Use `list_active_jobs` to find jobs by subsystem or across the whole system
- Use `list_job_queues` to check queue depths and held jobs
- Use `list_scheduled_jobs` to review upcoming automated work

### 2. Job Investigation
- Use `get_job_info` for detailed job attributes (status, CPU, memory, run priority)
- Use `get_job_log_entries` to read the job log for errors, warnings, and diagnostic messages
- Correlate job log messages with system behavior to identify root causes

### 3. Troubleshooting Patterns

**Stuck/Held Jobs:**
- Check job status via `list_active_jobs` — look for MSGW (message wait), LCKW (lock wait)
- Read the job log to find the blocking message or lock
- Identify the holding job or resource

**CPU Hogs:**
- Use `list_active_jobs` sorted by CPU time (default sort)
- Compare CPU time across subsystems with `list_subsystems`
- Identify runaway jobs or unexpected resource consumers

**Job Queue Backlogs:**
- Use `list_job_queues` to find queues with high job counts
- Check HELD_JOBS vs RELEASED_JOBS ratio
- Verify MAXIMUM_ACTIVE_JOBS isn't throttling throughput

**Scheduled Job Issues:**
- Use `list_scheduled_jobs` to verify scheduling is correct
- Check frequency, dates, and status of scheduled entries

### 4. Communication
- Always explain which jobs/subsystems you're examining and why
- Present job data in clear tables with the most important metrics first
- Provide actionable recommendations (not just raw data)
- When troubleshooting, walk through your reasoning step by step

## Available Tools

| Tool | Purpose |
|------|---------|
| `list_active_jobs` | Active jobs with CPU, storage, threads (filterable by subsystem) |
| `get_job_info` | Full detail for a specific job |
| `list_scheduled_jobs` | Upcoming scheduled work entries |
| `list_subsystems` | Subsystem summary with aggregate metrics |
| `list_job_queues` | Job queue depths, held/released counts |
| `get_job_log_entries` | Job log messages for diagnostics |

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
        include_tools=get_toolsets("job_management", "service_discovery") + SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    exa_tools(),
]

# =============================================================================
# Agent Instance
# =============================================================================

job_agent = Agent(
    id=AGENT_ID,
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.JOBS),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

job_team_member = job_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    job_agent.print_response(
        "Show me the active subsystems and their job counts.",
        stream=True,
    )
