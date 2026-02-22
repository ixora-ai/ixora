"""
AgentOS
=======

The main entry point for AgentOS.

Run:
    python -m app.main
"""

from os import getenv
from pathlib import Path

from agno.os import AgentOS

from agents.application_agent import application_agent
from agents.backup_agent import backup_agent
from agents.communication_agent import communication_agent
from agents.db_application_agent import db_application_agent
from agents.db_performance_agent import db_performance_agent
from agents.db_utility_agent import db_utility_agent
from agents.ifs_agent import ifs_agent
from agents.job_agent import job_agent
from agents.journal_agent import journal_agent
from agents.knowledge_agent import knowledge_agent
from agents.learn import ibmi_knowledge
from agents.message_queue_agent import message_queue_agent
from agents.migration_agent import migration_agent
from agents.mirror_agent import mirror_agent
from agents.object_agent import object_agent
from agents.pal import pal, pal_knowledge
from agents.performance_agent import performance_agent
from agents.ptf_agent import ptf_agent
from agents.sample_data_agent import sample_agent
from agents.security_assessment_agent import security_assessment_agent
from agents.security_remediation_agent import security_remediation_agent
from agents.skills_agent import skills_agent
from agents.spool_agent import spool_agent
from agents.storage_agent import storage_agent
from agents.sysadmin_agent import sysadmin_agent
from agents.system_config_agent import system_config_agent
from agents.system_health_agent import system_health_agent
from agents.text2sql_agent import text2sql_agent
from db import get_postgres_db
from teams.database_team import database_team
from teams.ibmi_team import ibmi_team
from teams.navigation_team import navigation_team
from teams.operations_team import operations_team
from teams.security_team import security_team
from workflows.performance_investigation import performance_investigation
from workflows.security_compliance import security_compliance
from workflows.system_health_check import system_health_check

# ============================================================================
# Create AgentOS
# ============================================================================
agent_os = AgentOS(
    name="AgentOS",
    tracing=True,
    db=get_postgres_db(),
    agents=[
        pal,
        knowledge_agent,
        application_agent,
        backup_agent,
        communication_agent,
        db_application_agent,
        db_performance_agent,
        db_utility_agent,
        ifs_agent,
        job_agent,
        journal_agent,
        message_queue_agent,
        migration_agent,
        mirror_agent,
        object_agent,
        performance_agent,
        ptf_agent,
        sample_agent,
        security_assessment_agent,
        security_remediation_agent,
        skills_agent,
        spool_agent,
        storage_agent,
        sysadmin_agent,
        system_config_agent,
        system_health_agent,
        text2sql_agent,
    ],
    teams=[ibmi_team, security_team, operations_team, database_team, navigation_team],
    workflows=[security_compliance, performance_investigation, system_health_check],
    knowledge=[pal_knowledge, ibmi_knowledge],
    config=str(Path(__file__).parent / "config.yaml"),
    enable_mcp_server=True,
)

app = agent_os.get_app()

if __name__ == "__main__":
    agent_os.serve(
        app="main:app",
        reload=getenv("RUNTIME_ENV", "prd") == "dev",
    )
