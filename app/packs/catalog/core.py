"""Core pack — the knowledge bases every deployment ships.

The IBM i agents and the IBM i team are example manifests
(the ``ixora-ai/ibmi-examples`` repository).
"""

from __future__ import annotations

from app.packs import Pack, knowledge

CORE = Pack(
    id="core",
    name="Core",
    description=(
        "The shared knowledge bases; the IBM i agents and the IBM i team are "
        "example manifests in the ixora-ai/ibmi-examples repository."
    ),
    knowledge=(
        knowledge(
            "learned-knowledge",
            "learning:learned_knowledge",
            label="Learned Knowledge",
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
