"""IBM i Core pack — the default IBM i specialists, team, workflow, and KBs.

This pack is the pack-model expression of Ixora's original registry: the four
IBM i agents, the coordinating team, the multi-system security team, the
security-assessment workflow, and the three knowledge bases. Selecting it (or
``packs: all``) reproduces today's ``full.yaml`` deployment.
"""

from __future__ import annotations

from app.packs import Pack, agent, knowledge, team, workflow

IBMI_CORE = Pack(
    id="ibmi-core",
    name="IBM i Core",
    version="1.0",
    description=(
        "Core IBM i specialists, the coordinating team, the security "
        "assessment workflow, and shared knowledge bases."
    ),
    agents=(
        agent(
            "ibmi-agent",
            "agents.ibmi_agent:ibmi_assistant",
            label="IBM i Agent",
            description="Generalist IBM i agent: Db2 for i SQL, CL/PASE, docs, web.",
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
            description="Answers IBM i questions via RAG over curated documentation.",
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
        workflow(
            "security-assessment-v2",
            "workflows.security_assessment:security_assessment",
            label="Security Assessment Workflow",
            description="Researcher -> analyst -> devil's advocate assessment pipeline.",
        ),
    ),
    knowledge=(
        knowledge(
            "ibmi-knowledge",
            "learning:ibmi_knowledge",
            label="IBM i Knowledge Base",
            description="Curated IBM i documentation plus accumulated agent learnings.",
        ),
        knowledge(
            "security-knowledge",
            "knowledge.security.knowledge_base:security_knowledge",
            label="IBM i Security Knowledge",
            description="Security attack vectors, severity rules, and findings.",
        ),
        knowledge(
            "user-knowledge",
            "knowledge.user.knowledge_base:user_knowledge",
            label="User Documents",
            description="General-purpose KB for user-uploaded documents.",
        ),
    ),
)
