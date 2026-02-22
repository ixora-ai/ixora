# Workflows

Workflows are multi-step agent chains that break complex investigations into sequential and parallel phases. They use Agno's workflow primitives: `Step`, `Parallel`, `Router`, and `Condition`.

Workflows are registered in `app/main.py` and exposed to the triage team via `WorkflowTools`, allowing the team leader to invoke them when a user asks for a comprehensive investigation.

## Performance Investigation

**File:** `workflows/performance_investigation.py`
**ID:** `performance-investigation`
**Trigger:** "the system is slow", "run a performance investigation"

A 4-step smart triage workflow that captures data, classifies the bottleneck, deep-dives on the specific issue, and generates recommendations.

```
Step 1: Capture System Snapshot
  (CPU, memory, jobs, I/O, temp storage)
            |
            v
Step 2: Classify Bottleneck
  (CPU-BOUND | MEMORY-BOUND | IO-BOUND | JOB-CONTENTION | HEALTHY)
            |
            v
Step 3: Router → Deep-Dive
            |
     +------+------+------+------+
     |      |      |      |      |
    CPU   Memory   I/O   Job   Healthy
   dive    dive   dive  dive  summary
            |
            v
Step 4: Generate Recommendations
  (Immediate actions, short-term, monitoring)
```

**Router logic** (`bottleneck_router`): Parses the classifier's output for the keyword classification and routes to the matching deep-dive agent. I/O-bound falls through to the memory deep-dive. Unknown classifications route to the healthy summary.

Each deep-dive agent has domain-specific MCP tools and `ReasoningTools` for structured analysis.

## Security Compliance Assessment

**File:** `workflows/security_compliance.py`
**ID:** `security-compliance`
**Trigger:** "run a security audit", "comprehensive security assessment"

A 3-step workflow with parallel scanning, synthesis, and conditional remediation.

```
Step 1: Parallel Assessments
  +-----------------------------+----------------------------+
  | Security Vulnerability      | Library List Security      |
  | Assessment                  | Assessment                 |
  | (user privileges, file      | (system/user library list, |
  |  permissions, commands,     |  CHGSYSLIBL, vulnerable    |
  |  adopted authority)         |  libraries, search paths)  |
  +-----------------------------+----------------------------+
            |                              |
            +--------- merge -------------+
                        |
                        v
Step 2: Synthesize Findings
  (Executive summary, findings by severity, compliance score)
                        |
                        v
Step 3: Condition — has_critical_findings?
  YES → Generate Remediation Plan (CL commands, order of operations, verification)
  NO  → Workflow ends at synthesis report
```

**Condition logic** (`has_critical_findings`): Checks the synthesis output for both the word "critical" and action-related indicators like "immediate action" or "### critical". Only generates the remediation plan when critical findings exist.

## System Health Check

**File:** `workflows/system_health_check.py`
**ID:** `system-health-check`
**Trigger:** "how's everything?", "full system health check"

A 2-step workflow that runs parallel health probes and synthesizes a report card.

```
Step 1: Parallel Health Checks
  +------------------+------------------+------------------+
  | System Health    | PTF Currency     | Security Quick   |
  | (CPU, memory,    | (PTF groups,     | (*ALLOBJ users,  |
  |  disk, ASP,      |  outdated groups,|  *PUBLIC files,  |
  |  network, sysval)|  critical PTFs)  |  impersonation)  |
  +------------------+------------------+------------------+
           |                  |                   |
           +------------ merge ------------------+
                          |
                          v
Step 2: Health Report Synthesis
  (Red / Yellow / Green report card with domain breakdown)
```

Each parallel agent produces a one-line status at the end of its report (`HEALTHY`/`WARNING`/`CRITICAL` for system health, `CURRENT`/`NEEDS_UPDATE`/`CRITICAL` for PTF, `SECURE`/`NEEDS_REVIEW`/`VULNERABLE` for security). The synthesis agent uses `ReasoningTools` to correlate findings across domains and produce the final rating.

## Invocation

Workflows can be invoked three ways:

1. **Via the triage team** — The team leader calls `WorkflowTools` when a user asks for a comprehensive investigation
2. **Via the API** — Registered as workflows in `AgentOS`, accessible through the `/workflows` endpoint
3. **Via the CLI** — `python cli.py --agent wf-performance`, `wf-security`, or `wf-health`
