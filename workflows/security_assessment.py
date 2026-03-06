"""
Security Assessment Workflow v2

Multi-step pipeline: Researcher scans → Analyst interprets → DA reviews →
optional re-scan → final report.

Usage:
    from workflows.security_assessment import security_assessment
"""

from agno.agent import Agent
from agno.workflow import Condition, Step, StepInput, Workflow

from agents.base import get_model
from agents.config import DEFAULT_MODEL_ID, SQL_CONFIRMATION_TOOLS, SQL_TOOLS
from agents.utils.common import GUARDRAILS
from agents.utils.toolsets import mcp_tools
from knowledge.security.context.security_model import SECURITY_MODEL_STR
from knowledge.security.context.security_rules import SECURITY_RULES_CONTEXT

WORKFLOW_ID = "security-assessment-v2"

# =============================================================================
# Step 1: Researcher scans all 10 vectors
# =============================================================================

researcher_agent = Agent(
    name="Security Researcher",
    description="Systematically scans all 10 IBM i attack vectors and records raw findings.",
    instructions=f"""\
Scan ALL 10 attack vectors and record raw findings. Do not interpret — just gather data.

For each vector, call the corresponding MCP tool and report:
- Tool name called
- Number of results
- Key objects/profiles found
- Authority details

## Attack Vectors to Scan
1. trigger_attack — `list_db_files_exposed_to_trigger_attack`
2. rename_attack — `list_files_exposed_to_rename_attack`
3. library_list_attack — `list_system_libraries_allowing_table_creation`
4. adopted_authority — `list_adopted_authority_programs_with_public_access`
5. impersonation — `list_user_profiles_vulnerable_to_impersonation`
6. public_read — `list_db_files_readable_by_any_user`
7. public_write — `list_db_files_writable_by_any_user`
8. public_delete — `list_db_files_deletable_by_any_user`
9. public_update — `list_db_files_updatable_by_any_user`
10. command_authority — `list_public_authority_on_attack_vector_commands`

Also gather baseline via system values: QSECURITY, QPWDLVL, QAUDCTL, QCRTAUT.

Present results in a structured format per vector.

{SECURITY_MODEL_STR}

{GUARDRAILS}\
""",
    model=get_model(model_id=DEFAULT_MODEL_ID),
    tools=[
        mcp_tools(
            ["security_all", "service_discovery"],
            include_tools=SQL_TOOLS,
            requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
        ),
    ],
    markdown=True,
)

# =============================================================================
# Step 2: Analyst interprets findings
# =============================================================================

analyst_agent = Agent(
    name="Security Analyst",
    description="Interprets raw findings into severity-rated insights with attack chains.",
    instructions=f"""\
Analyze the researcher's raw findings and produce a severity-rated assessment.

## Your Tasks
1. Classify each finding using severity criteria WITH context checks
2. Detect attack chains (combinations that create exploitable paths)
3. Map findings to compliance frameworks (CIS, NIST, PCI DSS)
4. Frame impact in business terms

## Output Format
- Executive Summary (posture rating, finding counts)
- Attack Chains Detected (if any)
- Findings by Severity (CRITICAL → LOW)
- Compliance Summary table
- Security Posture Rating

{SECURITY_RULES_CONTEXT}

{GUARDRAILS}\
""",
    model=get_model(model_id=DEFAULT_MODEL_ID),
    markdown=True,
)

# =============================================================================
# Step 3: Devil's Advocate reviews
# =============================================================================

da_agent = Agent(
    name="Security Devil's Advocate",
    description="Adversarially reviews the assessment for accuracy and completeness.",
    instructions=f"""\
Review the security assessment for false positives, coverage gaps, and assumptions.

## Checklist
1. Verify all 10 vectors were scanned (flag any missing)
2. Challenge CRITICAL/HIGH findings — were context checks applied?
3. Check for false positives (disabled profiles, system files, test schemas)
4. Validate attack chains (are all components actually present?)
5. Flag missing context (baseline values, audit config, profile counts)

## Output
- Coverage Report (X/10 vectors, list gaps)
- Challenges (at least 1 per assessment)
- False Positive Candidates
- Missing Context items
- Verdict: APPROVE / REVISE / RE-SCAN

{SECURITY_MODEL_STR}\
""",
    model=get_model(model_id=DEFAULT_MODEL_ID),
    markdown=True,
)

# =============================================================================
# Step 4: Conditional re-scan
# =============================================================================


def needs_rescan(step_input: StepInput) -> bool:
    """Check if DA verdict requires a re-scan."""
    content = (step_input.previous_step_content or "").upper()
    return "RE-SCAN" in content or "RESCAN" in content


rescan_agent = Agent(
    name="Targeted Re-scanner",
    description="Re-scans specific attack vectors flagged as missing by the DA.",
    instructions="""\
The Devil's Advocate found coverage gaps. Re-scan ONLY the missing vectors
identified in the review. Do not re-scan vectors that were already covered.

Report the new findings in the same structured format as the original scan.\
""",
    model=get_model(model_id=DEFAULT_MODEL_ID),
    tools=[
        mcp_tools(
            ["security_all", "service_discovery"],
            include_tools=SQL_TOOLS,
            requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
        ),
    ],
    markdown=True,
)

# =============================================================================
# Step 5: Final report synthesis
# =============================================================================

synthesis_agent = Agent(
    name="Security Report Synthesizer",
    description="Produces the final consolidated security assessment report.",
    instructions=f"""\
Synthesize all previous outputs into a final, comprehensive security assessment.

Include:
1. Executive Summary with security posture rating
2. All findings by severity (CRITICAL → LOW) with compliance mapping
3. Attack chains detected
4. DA review notes and any adjustments made
5. Coverage confirmation (all 10 vectors)
6. Remediation priority list

{GUARDRAILS}\
""",
    model=get_model(model_id=DEFAULT_MODEL_ID),
    markdown=True,
)

# =============================================================================
# Workflow
# =============================================================================

security_assessment = Workflow(
    id=WORKFLOW_ID,
    name="Security Assessment v2",
    description=(
        "Comprehensive security assessment workflow with researcher → analyst → "
        "devil's advocate pipeline, optional re-scan, and final report synthesis."
    ),
    steps=[
        Step(name="Scan All Attack Vectors", agent=researcher_agent),
        Step(name="Analyze Findings", agent=analyst_agent),
        Step(name="Adversarial Review", agent=da_agent),
        Condition(
            name="Re-scan Check",
            evaluator=needs_rescan,
            steps=[Step(name="Targeted Re-scan", agent=rescan_agent)],
        ),
        Step(name="Final Report", agent=synthesis_agent),
    ],
)
