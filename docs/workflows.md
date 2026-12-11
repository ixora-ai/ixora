# Workflows

A workflow is a fixed pipeline of agent steps built from agno's `Workflow`, `Step`, `Condition`, `Parallel`, and `Router` primitives. Workflows are declared in a pack under `app/packs/catalog/`, like agents and teams.

No workflow is deployed today. The one workflow in the tree, Security Assessment, has its pack entry commented out.

## Inventory

<!-- When adding a workflow, add a row here and a section below. -->

| Workflow ID | Name | File | Steps | Deployed |
|---|---|---|---|---|
| `security-assessment-v2` | Security Assessment Workflow | `workflows/security_assessment.py` | 5 | No |

## Security Assessment Workflow

Scans IBM i attack vectors, rates the findings, reviews the result for gaps, re-scans when the review asks for it, and writes a report by severity.

| Step | Agent | Defined in |
|---|---|---|
| 1. Scan All Attack Vectors | Security Researcher (`security_all` and `service_discovery` toolsets) | `workflows/security_assessment.py` |
| 2. Analyze Findings | `ibmi-security-analyst`: severity, attack chains, compliance mapping | `workflows/agents/security_analyst.py` |
| 3. Adversarial Review | `ibmi-security-devils-advocate`: coverage gaps, false positives, missing context | `workflows/agents/security_devils_advocate.py` |
| 4. Re-scan Check | Condition: runs Targeted Re-scanner when step 3's output contains `RE-SCAN` or `RESCAN` (any case) | `workflows/security_assessment.py` |
| 5. Final Report | Security Report Synthesizer | `workflows/security_assessment.py` |

The researcher's instructions embed `SECURITY_MODEL_STR`, the attack-vector model built from the security knowledge JSON (see [knowledge.md](knowledge.md)).

### Deploy it

1. In `app/packs/catalog/ibmi_core.py`, uncomment the `workflow(...)` entry and add `workflow` to the `from app.packs import ...` line.
2. Run `make manifest`.
3. Restart the API: `docker compose restart agentos-api`.

### Run it

- CLI: workflow commands are gated. Enable them with `ixora features enable workflows`, then `ixora workflows run <workflow_id> '<message>'`.
- API: `POST /workflows/{workflow_id}/runs`.
- Python: `from workflows.security_assessment import security_assessment`.

The step agents that carry IBM i tools (the researcher and the re-scanner) are code-defined agents. A code-defined agent has no connection to run on, because only a manifest agent's sources name one, so each of their IBM i tool calls returns a runtime error ("uses IBM i tools without a sources: block") instead of running, until the step agents are rewritten as manifest agents.

## Archived workflows

`_archive/workflows/` holds three experimental workflows from earlier development: `performance_investigation.py`, `security_compliance.py`, and `system_health_check.py`. They are not maintained.

## Add a workflow

1. Create `workflows/<name>.py` with a `WORKFLOW_ID` constant and a `Workflow` built from `Step`, `Parallel`, `Router`, or `Condition`.
2. Put workflow-specific agents in `workflows/agents/`.
3. Add a `workflow(...)` entry to a pack in `app/packs/catalog/`, as in the commented-out Security Assessment entry.
4. Run `make manifest`.
5. Add a row to the inventory above and to the artifact index in [deployment.md](deployment.md).
6. Restart the API and verify with `ixora workflows list`.
