"""IBM i Core pack — the default IBM i specialists, team, and KBs.

This pack is the pack-model expression of Ixora's original registry: the four
IBM i agents, the coordinating team, and the three knowledge bases. The
multi-system security team and the security-assessment workflow are kept
in-tree but commented out below — uncomment their entries to deploy them.
"""

from __future__ import annotations

from app.packs import Pack, agent, knowledge, team

IBMI_CORE = Pack(
    id="ibmi-core",
    name="IBM i Core",
    description=(
        "Core IBM i specialists, the coordinating team, and shared knowledge bases."
    ),
    agents=(
        agent(
            "ibmi-agent",
            "agents.ibmi_agent:ibmi_assistant",
            label="IBM i Agent",
            description="Generalist IBM i agent: Db2 for i SQL, CL, docs, web.",
        ),
        agent(
            "ibmi-security-agent",
            "agents.ibmi_security_agent:security_assistant",
            label="IBM i Security Agent",
            description="Investigates IBM i security posture across attack domains.",
        ),
        agent(
            "ibmi-sysadmin-agent",
            "agents.ibmi_sysadmin_agent:sysadmin_agent",
            label="IBM i Sys Admin Agent",
            description="Jobs, job logs, performance, PTFs, CVEs, and configuration.",
        ),
        agent(
            "ibmi-knowledge-agent",
            "agents.ibmi_knowledge_agent:knowledge_agent",
            label="IBM i Knowledge Agent",
            description="Answers IBM i questions from user-uploaded documents and web search.",
        ),
    ),
    teams=(
        team(
            "ibmi-team",
            "teams.ibmi_team:ibmi_team",
            label="IBM i Team",
            description="Coordinates the four IBM i specialists into one surface.",
        ),
        # team(
        #     "multi-system-security",
        #     "teams.multi_system_security:multi_system_security_team",
        #     label="Multi-System Security Team",
        #     description="Fans security scans across all connected IBM i systems.",
        # ),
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
            label="IBM i Knowledge Base",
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
