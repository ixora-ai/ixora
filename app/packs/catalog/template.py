"""TEMPLATE — copy this file to ship a new pack.

This is the canonical example of adding a pack of future agents/teams/workflows.
It is intentionally NOT in ``ALL_PACKS``: the modules it references
(``agents.ibmi_work_management`` etc.) don't exist — it is a worked example, an
IBM i Work Management pack, to copy and edit. To ship a pack for real:

1. Copy this file to ``app/packs/catalog/<your_pack>.py`` and replace the ids,
   labels, and ``"module:attr"`` targets with your own. Write the agent, team
   and workflow modules first: a code-defined agent is an agno ``Agent``
   module that must not carry ``IBMiToolkit`` (the run guard answers 409
   ``agent_needs_conversion``); an IBM i agent is a manifest, as in
   the ``ixora-ai/ibmi-examples`` repository.
2. Add your pack to ``app/packs/catalog/__init__.py``'s ``ALL_PACKS``.
3. Run ``make manifest``.

That is the entire "add a pack" operation — one pack file plus one import line.
Note ``depends_on=("core",)``: selecting this pack pulls core in
wholesale, and the ``needs=`` edges below are cross-pack sanity checks, not a
second dependency graph.
"""

from __future__ import annotations

from app.packs import Pack, agent, knowledge, team, workflow

TEMPLATE_PACK = Pack(
    id="work-management",
    name="IBM i Work Management",
    description="Jobs, subsystems, job queues, and lock-contention monitoring.",
    depends_on=("core",),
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
            needs=("learned-knowledge", "work-management-knowledge"),
        ),
    ),
    teams=(
        team(
            "work-management-team",
            "teams.work_management_team:work_management_team",
            label="Work Management Team",
            description="Coordinates the work-management agent.",
            needs=("work-management-agent",),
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
