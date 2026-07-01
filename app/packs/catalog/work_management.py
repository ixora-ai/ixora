"""TEMPLATE — IBM i Work Management pack (the canonical "ship a new pack" example).

This is the reference for how a future pack of agents/teams/workflows is added.
It is deliberately NOT in ``ALL_PACKS`` yet: the modules it references
(``agents.ibmi_work_management`` etc.) don't exist. To ship it for real:

1. Write the agent/team/workflow modules (see ``agents/cookbook/system_health.py``
   for the two-variant agent pattern) and the knowledge base.
2. Add ``WORK_MANAGEMENT`` to ``app/packs/catalog/__init__.py``'s ``ALL_PACKS``.
3. Run ``make manifest``.

That is the entire "add a pack" operation — one pack file plus one import line.
Note ``depends_on=("ibmi-core",)``: selecting this pack pulls ibmi-core in
wholesale, and the ``needs=`` edges below are cross-pack sanity checks, not a
second dependency graph.
"""

from __future__ import annotations

from app.packs import Pack, agent, knowledge, team, workflow

WORK_MANAGEMENT = Pack(
    id="work-management",
    name="IBM i Work Management",
    version="1.0",
    description="Jobs, subsystems, job queues, and lock-contention monitoring.",
    depends_on=("ibmi-core",),
    knowledge=(
        knowledge(
            "work-management-knowledge",
            "knowledge.work_management.knowledge_base:work_management_knowledge",
            label="Work Management Knowledge",
            description="Work-management SQL patterns and job-state playbooks.",
        ),
    ),
    agents=(
        agent(
            "work-management-agent",
            "agents.ibmi_work_management:work_management_agent",
            label="IBM i Work Management Agent",
            description="Monitors jobs, subsystems, and job queues; replaces WRKACTJOB.",
            needs=("ibmi-knowledge", "work-management-knowledge"),
        ),
    ),
    teams=(
        team(
            "work-management-team",
            "teams.work_management_team:work_management_team",
            label="Work Management Team",
            description="Coordinates work-management with the core IBM i specialists.",
            needs=("work-management-agent", "ibmi-agent"),
        ),
    ),
    workflows=(
        workflow(
            "job-health-report",
            "workflows.job_health:job_health_report",
            label="Job Health Report",
            description="Scheduled subsystem + long-running-SQL sweep with a report.",
        ),
    ),
)
