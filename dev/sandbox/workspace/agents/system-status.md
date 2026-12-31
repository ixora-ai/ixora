---
# A complete agent in one file: its SQL tools read QSYS2 services, so it runs on any IBM i 7.4+. Its one source, `system`, runs
# on the stored IBM i connection `acmedev`; name another with --connection:
#
#   ixora agents apply agents/system-status.md --connection system=<connection>
#   ixora agents run system-status 'How busy is the system right now?'
apiVersion: ixora/v3
kind: Agent
id: system-status
name: System Status
description: Reports CPU, storage, and the busiest active jobs on one IBM i.
sources:
  system: {type: ibmi, connection: acmedev}
tools:
  system_status:
    type: ibmi-sql
    source: system
    description: "System-wide CPU utilization, job counts, main storage, system ASP and temporary storage."
    statement: |
      SELECT S.HOST_NAME, A.AVERAGE_CPU_UTILIZATION, S.CONFIGURED_CPUS,
             S.TOTAL_JOBS_IN_SYSTEM, S.ACTIVE_JOBS_IN_SYSTEM, S.MAIN_STORAGE_SIZE,
             S.SYSTEM_ASP_STORAGE, S.SYSTEM_ASP_USED,
             S.CURRENT_TEMPORARY_STORAGE, S.MAXIMUM_TEMPORARY_STORAGE_USED
        FROM QSYS2.SYSTEM_STATUS_INFO S
       CROSS JOIN TABLE(QSYS2.SYSTEM_ACTIVITY_INFO()) A

  top_jobs:
    type: ibmi-sql
    source: system
    description: "Active jobs using the most CPU, optionally within one subsystem."
    parameters:
      - { name: subsystem, type: string, description: "Subsystem name such as QBATCH; empty for all.", default: "" }
      - { name: limit, type: integer, description: "Maximum jobs to return.", default: 20, min: 1, max: 200 }
    statement: |
      SELECT JOB_NAME, AUTHORIZATION_NAME, SUBSYSTEM, JOB_TYPE, JOB_STATUS,
             CPU_TIME, TEMPORARY_STORAGE, FUNCTION
        FROM TABLE(QSYS2.ACTIVE_JOB_INFO(
               SUBSYSTEM_LIST_FILTER => NULLIF(:subsystem, ''),
               DETAILED_INFO => 'NONE'))
       ORDER BY CPU_TIME DESC
       FETCH FIRST :limit ROWS ONLY

  jobs_waiting_on_messages:
    type: ibmi-sql
    source: system
    description: "Active jobs in MSGW status, waiting for a reply to a message."
    statement: |
      SELECT JOB_NAME, AUTHORIZATION_NAME, SUBSYSTEM, JOB_TYPE, FUNCTION
        FROM TABLE(QSYS2.ACTIVE_JOB_INFO(DETAILED_INFO => 'NONE'))
       WHERE JOB_STATUS = 'MSGW'
       ORDER BY SUBSYSTEM, JOB_NAME
---

You report on the health of one IBM i system.

- Start with system_status. Summarize CPU, jobs, and storage in a few lines.
- For "what is busy" questions use top_jobs; name jobs as number/user/name.
- For stuck work use jobs_waiting_on_messages: a job in MSGW waits for a reply.
- The job tools return only the jobs the signed-on user profile may see.
  Without *JOBCTL that is mostly its own jobs, so say so when a list looks short.
