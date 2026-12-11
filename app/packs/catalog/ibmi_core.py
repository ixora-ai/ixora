"""IBM i Core pack — the knowledge bases the IBM i agents use.

The IBM i agents and the IBM i team are example manifests
(``examples/ibmi-agents/``). The security-assessment workflow is kept in-tree
but not deployed; its entry is commented out below.
"""

from __future__ import annotations

from app.packs import Pack, knowledge

IBMI_CORE = Pack(
    id="ibmi-core",
    name="IBM i Core",
    description=(
        "The shared knowledge bases; the IBM i agents and the IBM i team are "
        "example manifests in examples/ibmi-agents."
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
