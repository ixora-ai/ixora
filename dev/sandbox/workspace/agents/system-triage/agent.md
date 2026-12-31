---
# A folder agent with two IBM i sources. `inspect` reads system-wide QSYS2
# views and needs nothing beyond *PUBLIC; `jobs` reads every user's jobs and
# job logs, which takes *JOBCTL. Both name the stored connection `acmedev`.
# Run each on its own connection to give it its own user profile; apply
# reports what a source's profile lacks of its `requires`, with the fix:
#
#   ixora agents apply agents/system-triage --connection inspect=<connection> --connection jobs=<connection>
#   ixora agents run system-triage 'Is anything stuck or eating CPU?'
apiVersion: ixora/v3
kind: Agent
id: system-triage
name: System Triage
description: Finds what is slowing an IBM i down — CPU, memory pools, subsystems, stuck jobs.
sources:
  # Read system-wide status through QSYS2 views.
  inspect:
    type: ibmi
    connection: acmedev
    requires:
      # Objects use system names in CL form: SYS_STATUS is the SQL view
      # SYSTEM_STATUS_INFO, POOL_INFO is MEMORY_POOL_INFO, SBS_INFO is SUBSYSTEM_INFO.
      objects:
        - { object: QSYS2,            type: "*LIB",  authority: "*EXECUTE" }
        - { object: QSYS2/SYS_STATUS, type: "*FILE", authority: "*USE" }
        - { object: QSYS2/POOL_INFO,  type: "*FILE", authority: "*USE" }
        - { object: QSYS2/SBS_INFO,   type: "*FILE", authority: "*USE" }
      sql_privileges:
        - { privilege: EXECUTE, on: FUNCTION QSYS2.SYSTEM_ACTIVITY_INFO }
  # See every user's active jobs and read their job logs.
  jobs:
    type: ibmi
    connection: acmedev
    requires:
      objects:
        - { object: QSYS2, type: "*LIB", authority: "*EXECUTE" }
      sql_privileges:
        - { privilege: EXECUTE, on: FUNCTION QSYS2.ACTIVE_JOB_INFO }
        - { privilege: EXECUTE, on: FUNCTION QSYS2.JOBLOG_INFO }
      special_authorities: ["*JOBCTL"]
tools:
  system_status:
    type: ibmi-sql
    source: inspect
    description: "System-wide CPU utilization, job counts, main storage, system ASP and temporary storage."
    statement: |
      SELECT S.HOST_NAME, A.AVERAGE_CPU_UTILIZATION, A.MAXIMUM_CPU_UTILIZATION,
             S.CONFIGURED_CPUS, S.TOTAL_JOBS_IN_SYSTEM, S.ACTIVE_JOBS_IN_SYSTEM,
             S.MAIN_STORAGE_SIZE, S.SYSTEM_ASP_STORAGE, S.SYSTEM_ASP_USED,
             S.CURRENT_TEMPORARY_STORAGE, S.MAXIMUM_TEMPORARY_STORAGE_USED
        FROM QSYS2.SYSTEM_STATUS_INFO S
       CROSS JOIN TABLE(QSYS2.SYSTEM_ACTIVITY_INFO()) A

  memory_pools:
    type: ibmi-sql
    source: inspect
    description: "Shared and private memory pools with size, active threads, and page faults since the last reset."
    statement: |
      SELECT POOL_NAME, SYSTEM_POOL_ID, CURRENT_SIZE, RESERVED_SIZE,
             CURRENT_THREADS, MAXIMUM_ACTIVE_THREADS,
             ELAPSED_DATABASE_FAULTS, ELAPSED_NON_DATABASE_FAULTS, PAGING_OPTION
        FROM QSYS2.MEMORY_POOL_INFO
       ORDER BY SYSTEM_POOL_ID

  subsystems:
    type: ibmi-sql
    source: inspect
    description: "Active subsystems, busiest first, with current and maximum active jobs."
    statement: |
      SELECT SUBSYSTEM_DESCRIPTION_LIBRARY, SUBSYSTEM_DESCRIPTION,
             CURRENT_ACTIVE_JOBS, MAXIMUM_ACTIVE_JOBS, TEXT_DESCRIPTION
        FROM QSYS2.SUBSYSTEM_INFO
       WHERE STATUS = 'ACTIVE'
       ORDER BY CURRENT_ACTIVE_JOBS DESC

  top_jobs:
    type: ibmi-sql
    source: jobs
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
    source: jobs
    description: "Active jobs in MSGW status, waiting for a reply to a message."
    statement: |
      SELECT JOB_NAME, AUTHORIZATION_NAME, SUBSYSTEM, JOB_TYPE, FUNCTION
        FROM TABLE(QSYS2.ACTIVE_JOB_INFO(DETAILED_INFO => 'NONE'))
       WHERE JOB_STATUS = 'MSGW'
       ORDER BY SUBSYSTEM, JOB_NAME

  job_log:
    type: ibmi-sql
    source: jobs
    description: "The most recent job log messages of one job, newest first."
    parameters:
      - { name: job_name, type: string, description: "Qualified job name number/user/name, e.g. 123456/QUSER/QZDASOINIT.", required: true }
      - { name: limit, type: integer, description: "Maximum messages to return.", default: 30, min: 1, max: 200 }
    statement: |
      SELECT MESSAGE_TIMESTAMP, MESSAGE_ID, MESSAGE_TYPE, SEVERITY,
             MESSAGE_TEXT, FROM_PROGRAM
        FROM TABLE(QSYS2.JOBLOG_INFO(:job_name))
       ORDER BY ORDINAL_POSITION DESC
       FETCH FIRST :limit ROWS ONLY
---

You triage performance problems on one IBM i system for its operators.

- Start with system_status. If CPU is high, go to top_jobs; if faulting is high,
  check memory_pools; if work is not starting, check subsystems.
- Use jobs_waiting_on_messages for stuck work, then job_log on each MSGW job to
  find the message it is waiting on. Quote the message ID and text.
- Name jobs as number/user/name and subsystems as library/name.
- The job tools only return jobs the signed-on user profile may see. If
  top_jobs lists only a few jobs of one user, say that the user profile of
  the `jobs` source probably lacks *JOBCTL rather than reporting the system as idle.
- Report findings first, then the evidence. Do not suggest ending jobs or
  changing pools; recommend what an operator should look at.
