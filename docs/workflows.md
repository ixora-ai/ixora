# Workflows

Workflows are multi-step agent pipelines that break complex investigations into sequential phases. They use Agno's `Workflow`, `Step`, and `Condition` primitives.

Workflows are registered in the component registry under `app/packs/` (loaded into AgentOS at startup by `app/factory.py`) and accessible through the API. Copy the shape of an existing pack entry under `app/packs/catalog/`.

## Workflow Inventory

<!-- When adding a new workflow, add a row here and a detail section below. -->

| Workflow ID | Name | File | Steps |
|-------------|------|------|-------|
| `security-assessment-v2` | Security Assessment | `workflows/security_assessment.py` | 5 (scan → analyze → review → conditional re-scan → report) |

### Security Assessment Workflow

**File:** `workflows/security_assessment.py`
**ID:** `security-assessment-v2`
**Trigger:** "run a security audit", "comprehensive security assessment"

A 5-step pipeline that scans all IBM i attack vectors, interprets findings, reviews for completeness, and produces a severity-rated report.

```
Step 1: Scan All Attack Vectors
  (researcher agent — scans 10+ attack domains via MCP tools)
                |
                v
Step 2: Analyze Findings
  (security_analyst — severity ratings, attack chains, compliance mapping)
                |
                v
Step 3: Adversarial Review
  (security_devils_advocate — coverage gaps, false positives, context checks)
                |
                v
Step 4: Condition — re-scan needed?
  YES → Re-scan missing vectors (researcher re-runs specific domains)
  NO  → Continue to report
                |
                v
Step 5: Final Report Synthesis
  (synthesis agent — consolidated report by severity)
```

**Workflow-specific agents** (in `workflows/agents/`):

| Agent | File | Role |
|-------|------|------|
| Security Analyst | `workflows/agents/security_analyst.py` | Interprets raw findings into severity-rated insights with attack chain detection and compliance mapping |
| Security Devil's Advocate | `workflows/agents/security_devils_advocate.py` | Reviews assessment for coverage gaps, false positives, and missing context |

The researcher and synthesis agents are defined inline in the workflow file.

## Invocation

Workflows can be invoked two ways:

1. **Via the API** — Registered in AgentOS, accessible through `/workflows/{workflow_id}`
2. **Direct import** — `from workflows.security_assessment import security_assessment`

## Archived Workflows

The `_archive/workflows/` directory contains three experimental workflows from earlier development: Performance Investigation, Security Compliance, and System Health Check. See `_archive/docs/` for their original documentation.

## Adding a New Workflow

1. Create `workflows/new_workflow.py` with `WORKFLOW_ID` constant
2. Define steps using Agno's `Step`, `Parallel`, `Router`, `Condition` primitives
3. Create any workflow-specific agents in `workflows/agents/`
4. Register in the component registry under `app/packs/` — add a workflow entry to the appropriate pack in `app/packs/catalog/`, mirroring an existing workflow entry
5. Add a row to the inventory table above and a detail section
