"""
Performance Investigation Workflow

Smart triage for "the system is slow." Captures a system snapshot, classifies
the bottleneck type, performs a targeted deep-dive, and generates recommendations.

Steps:
  1. Capture system snapshot (CPU, memory, jobs, I/O)
  2. Analyze and classify the bottleneck
  3. Deep-dive on identified bottleneck category
  4. Generate plain-English recommendations

Usage:
    from workflows.performance_investigation import performance_investigation
"""

from agno.agent import Agent
from agno.tools.reasoning import ReasoningTools
from agno.workflow import Router, Step, StepInput, Workflow

from agents.base import get_model
from agents.config import DEFAULT_MODEL_ID, SQL_CONFIRMATION_TOOLS, SQL_TOOLS
from agents.utils.common import GUARDRAILS
from agents.utils.tools import get_toolsets
from agents.utils.toolsets import mcp_tools

# =============================================================================
# Step 1: Capture system snapshot
# =============================================================================

snapshot_agent = Agent(
    name="System Snapshot Collector",
    description="Captures a comprehensive performance snapshot of the IBM i system.",
    instructions="""\
Gather a complete performance snapshot by running ALL of these checks:

1. System status (CPU utilization, job counts, memory)
2. System activity (real-time resource utilization)
3. Memory pool sizes and thread counts
4. Active jobs sorted by CPU time (top 20)
5. Temporary storage usage

Present ALL raw data. Do NOT analyze or make recommendations yet.
Just collect and organize the data clearly. End with a brief data summary
noting the key numbers: CPU%, memory used%, top CPU consumer, active job count.\
""",
    model=get_model(model_id=DEFAULT_MODEL_ID),
    tools=[
        mcp_tools(
            include_tools=get_toolsets("performance", "job_management") + SQL_TOOLS,
            requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
        ),
    ],
    markdown=True,
)

# =============================================================================
# Step 2: Classify the bottleneck
# =============================================================================

classifier_agent = Agent(
    name="Bottleneck Classifier",
    description="Analyzes system snapshot to classify the performance bottleneck.",
    instructions="""\
Analyze the system snapshot data and classify the primary bottleneck.

Use reasoning tools to think through the analysis step by step.

## Classification Categories

**CPU-BOUND**: CPU utilization > 80%, or one/few jobs consuming disproportionate CPU
**MEMORY-BOUND**: Memory pools at/near capacity, high paging rates, temp storage growing
**IO-BOUND**: High disk utilization, slow response times despite available CPU/memory
**JOB-CONTENTION**: Many jobs in LCKW/MSGW status, lock conflicts, queue backlogs
**HEALTHY**: All metrics within normal ranges, no significant bottleneck

## Output Format

State your classification as a single keyword on the first line:
CLASSIFICATION: <CPU-BOUND|MEMORY-BOUND|IO-BOUND|JOB-CONTENTION|HEALTHY>

Then explain your reasoning:
- What metrics led to this classification
- Confidence level (HIGH/MEDIUM/LOW)
- Secondary concerns if any\
""",
    model=get_model(model_id=DEFAULT_MODEL_ID),
    tools=[ReasoningTools()],
    markdown=True,
)

# =============================================================================
# Step 3: Deep-dive agents (router selects one)
# =============================================================================

cpu_deep_dive_agent = Agent(
    name="CPU Deep-Dive Analyst",
    description="Deep investigation of CPU-bound performance issues.",
    instructions="""\
The system has been classified as CPU-BOUND. Perform a targeted investigation:

1. Get the top 20 CPU-consuming jobs with full details
2. Check job types — are these interactive, batch, system?
3. Look for runaway jobs (single job consuming >30% CPU)
4. Check subsystem distribution of CPU load
5. Review job queues for batch job backlogs

Identify the specific jobs or patterns causing excessive CPU usage.
Provide specific job names and their CPU consumption.\
""",
    model=get_model(model_id=DEFAULT_MODEL_ID),
    tools=[
        mcp_tools(
            include_tools=get_toolsets("performance", "job_management") + SQL_TOOLS,
            requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
        ),
        ReasoningTools(),
    ],
    markdown=True,
)

memory_deep_dive_agent = Agent(
    name="Memory Deep-Dive Analyst",
    description="Deep investigation of memory-bound performance issues.",
    instructions="""\
The system has been classified as MEMORY-BOUND. Perform a targeted investigation:

1. Detailed memory pool analysis (current vs defined sizes, thread counts)
2. Temporary storage usage — named and unnamed buckets
3. Jobs consuming the most temporary storage
4. ASP utilization and disk capacity
5. System values related to memory (QMCHPOOL, QBASPOOL)

Identify what's consuming memory and whether pools need rebalancing.
Check for temp storage leaks (growing unnamed buckets).\
""",
    model=get_model(model_id=DEFAULT_MODEL_ID),
    tools=[
        mcp_tools(
            include_tools=get_toolsets("performance", "system_health", "job_management")
            + SQL_TOOLS,
            requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
        ),
        ReasoningTools(),
    ],
    markdown=True,
)

job_deep_dive_agent = Agent(
    name="Job Contention Deep-Dive Analyst",
    description="Deep investigation of job contention and lock issues.",
    instructions="""\
The system has been classified as JOB-CONTENTION. Perform a targeted investigation:

1. Find jobs in MSGW (message wait) or LCKW (lock wait) status
2. Check job queues for high depths or held queues
3. Look for lock conflicts on specific objects
4. Check subsystem job limits vs current counts
5. Review message queues (especially QSYSOPR) for blocking messages

Identify the specific contention points — which jobs are waiting, on what,
and what's holding them up.\
""",
    model=get_model(model_id=DEFAULT_MODEL_ID),
    tools=[
        mcp_tools(
            include_tools=get_toolsets(
                "job_management", "message_queue", "object_management"
            )
            + SQL_TOOLS,
            requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
        ),
        ReasoningTools(),
    ],
    markdown=True,
)

healthy_summary_agent = Agent(
    name="Healthy System Summarizer",
    description="Confirms system is healthy and provides optimization suggestions.",
    instructions="""\
The system has been classified as HEALTHY. Good news!

Provide a brief confirmation that all metrics are within normal ranges.
Then suggest 2-3 proactive optimizations the administrator could consider
for future performance improvements.\
""",
    model=get_model(model_id=DEFAULT_MODEL_ID),
    markdown=True,
)

# Deep-dive steps
cpu_step = Step(name="CPU Deep-Dive", agent=cpu_deep_dive_agent)
memory_step = Step(name="Memory Deep-Dive", agent=memory_deep_dive_agent)
job_step = Step(name="Job Contention Deep-Dive", agent=job_deep_dive_agent)
healthy_step = Step(name="Healthy Summary", agent=healthy_summary_agent)


def bottleneck_router(step_input: StepInput) -> list[Step]:
    """Route to the appropriate deep-dive based on classification."""
    content = (step_input.previous_step_content or "").upper()
    if "CPU-BOUND" in content:
        return [cpu_step]
    if "MEMORY-BOUND" in content:
        return [memory_step]
    if "JOB-CONTENTION" in content:
        return [job_step]
    if "IO-BOUND" in content:
        # I/O issues straddle memory and job — investigate both aspects
        return [memory_step]
    return [healthy_step]


# =============================================================================
# Step 4: Recommendations
# =============================================================================

recommendations_agent = Agent(
    name="Performance Recommendations",
    description="Generates actionable recommendations from performance investigation.",
    instructions=f"""\
Based on the full performance investigation (snapshot + classification + deep-dive),
generate a clear, actionable recommendations report.

## Output Format

### Performance Investigation Summary
- Bottleneck type identified
- Root cause(s)

### Immediate Actions (do now)
Numbered list of specific actions with commands where applicable.

### Short-Term Improvements (this week)
Numbered list with specific steps.

### Monitoring Recommendations
What to watch going forward and what thresholds to alert on.

Keep recommendations specific to IBM i — use CL commands, system values,
and IBM i concepts. Avoid generic advice.

{GUARDRAILS}\
""",
    model=get_model(model_id=DEFAULT_MODEL_ID),
    tools=[ReasoningTools()],
    markdown=True,
)

# =============================================================================
# Workflow
# =============================================================================

performance_investigation = Workflow(
    id="performance-investigation",
    name="Performance Investigation",
    description=(
        "Smart performance triage workflow: captures system snapshot, classifies "
        "the bottleneck (CPU, memory, I/O, job contention), performs a targeted "
        "deep-dive, and generates actionable recommendations."
    ),
    steps=[
        Step(name="Capture System Snapshot", agent=snapshot_agent),
        Step(name="Classify Bottleneck", agent=classifier_agent),
        Router(
            name="Bottleneck Deep-Dive Router",
            selector=bottleneck_router,  # type: ignore[arg-type]
            choices=[cpu_step, memory_step, job_step, healthy_step],
            description="Routes to the appropriate deep-dive based on bottleneck classification",
        ),
        Step(name="Generate Recommendations", agent=recommendations_agent),
    ],
)
