"""IBM i Core pack — the coordinating IBM i team and the knowledge bases.

The four standalone IBM i agents are catalog manifests (``catalog/``), which
an admin applies; the team keeps its code-defined members and runs on source
``system`` of the applied ``ibmi-agent`` (``runtime.resolve``). The
security-assessment workflow is kept in-tree but not deployed; its entry is
commented out below.
"""

from __future__ import annotations

from app.packs import Pack, knowledge, team

IBMI_CORE = Pack(
    id="ibmi-core",
    name="IBM i Core",
    description=(
        "The coordinating IBM i team and the shared knowledge bases; the IBM i "
        "agents are catalog manifests an admin applies."
    ),
    teams=(
        team(
            "ibmi-team",
            "teams.ibmi_team:ibmi_team",
            label="IBM i Team",
            description="Coordinates the four IBM i specialists into one surface.",
        ),
    ),
    workflows=(
        # workflow(
        #     "security-assessment-v2",
        #     "workflows.security_assessment:security_assessment",
        #     label="Security Assessment Workflow",
        #     description="Researcher -> analyst -> devil's advocate assessment pipeline.",
        # ),
    ),
    knowledge=(
        knowledge(
            "ibmi-knowledge",
            "learning:ibmi_knowledge",
            label="IBM i Learned Knowledge",
            description="Accumulated agent learnings (learned-knowledge store).",
        ),
        knowledge(
            "security-knowledge",
            "knowledge.security.knowledge_base:security_knowledge",
            label="IBM i Security Knowledge",
            description=(
                "Security findings store; curated attack-vector and severity "
                "content is present only after the KB loader runs."
            ),
        ),
        knowledge(
            "user-knowledge",
            "knowledge.user.knowledge_base:user_knowledge",
            label="User Documents",
            description="General-purpose KB for user-uploaded documents.",
        ),
    ),
)
