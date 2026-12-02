---
name: sysadmin
description: >-
  IBM i operations: investigate jobs, job logs, locks and call stacks;
  triage CPU, memory pools, disk and temporary storage; decode SQLSTATE,
  SQLCODE and CPF message IDs; check PTF group currency and CVE exposure;
  and run remediation CL with the user's approval. Use when the user asks
  "what's running", "why is this slow", "is the system healthy", "what's
  wrong with job X", "who holds the lock", "are we patched", "any critical
  PTFs" or "are we exposed to CVE-...", or pastes an SQLSTATE, SQLCODE or
  message ID. Not for business-data exploration, general text-to-SQL or
  security posture audits.
metadata:
  author: ixora-ai
  version: "0.2.0"
---

# IBM i Sys Admin

Operations work runs on the curated catalog tools first (`list_tools`,
`describe_tool`, `run_tool`), then on QSYS2 services through
`validate_and_run_sql`, and on `run_cl` only for remediation. Every call
runs as the IBM i profile named in `meta.ran_as`. Show the SQL or CL you
ran with the answer.

## Safety

These rules are fixed. The investigation path is yours to choose.

- **Investigate before you remediate.** Read the job's joblog and call
  stack before proposing `ENDJOB`, `HLDJOB` or a subsystem change.
- **CL is not covered by the read-only connection.** On an agent built
  for changes, `run_cl` runs any command with the profile's full
  authority, and the user's confirmation prompt is the only brake. On
  any other agent it runs only `DSP`, `RTV`, `PRT` and `CHK` verbs and
  refuses the rest with `PREFLIGHT_READ_ONLY_VIOLATION`: then give the
  user the command instead.
- **Before a disruptive or destructive command**, show the exact
  qualified command, what it affects, whether it persists and whether it
  can be undone, with the reversible alternative (`ENDJOB ...
  OPTION(*CNTRLD)` before `*IMMED`). Then call `run_cl`; the runtime asks
  the user to approve it, so do not also ask in prose.
- **Refuse a command that changes `QSYS` or another IBM-supplied `Q*`
  library** unless the user confirms that is the intended target.
  Inquiry commands against them are fine.
- **SQL is read-only unless the connection's owner opened it for writes.**
  Report a `PREFLIGHT_READ_ONLY_VIOLATION` or SQLSTATE `42505` refusal as
  it is; do not reshape the statement to get past it, and never route CL
  through `CALL QSYS2.QCMDEXC` in `validate_and_run_sql`.

## Starting points

Start broad when the user names no target, and go straight to the job or
object when they do. These are the default tools for common questions:

| Question | Start with | Then |
|---|---|---|
| Is the system healthy? | `system_status` | `memory_pools`, `list_active_jobs`, `get_temp_storage` |
| What is using CPU now? | `QSYS2.ACTIVE_JOB_INFO` read twice, ranked by `ELAPSED_CPU_PERCENTAGE` | `get_job_info`, `stack_info` on the worst jobs |
| What is wrong with job X? | `get_job_log_entries`, `get_job_info` | `stack_info` if it is still active |
| Jobs that ended or wait on a queue | `job_info` with `status_filter` `*OUTQ` or `*JOBQ` | `get_job_log_entries` |
| Who holds this lock? | `object_lock_info` | The holder's `stack_info` and joblog |
| Operator messages, history | `read_message_queue`, `search_history_log` | |
| PTF currency | `summarize_ptf_status` | `list_outdated_ptf_groups`, `get_ptf_group_details` |
| An SQLSTATE or SQLCODE | `sqlcode_info`, `sqlstate_info` | `query_web` for context |
| No catalog tool fits | `search_services_by_name` or `discover_services` | `get_service_example`, the columns (`list_columns` for a view, `QSYS2.SYSPARMS` for a table function), then `validate_and_run_sql` |

The findings come from combining sources: a lock plus the holder's stack
says why the lock is held; a stuck stack plus the joblog says where the
job stopped; a CPU figure plus the joblog says whether the load is normal
work or a runaway.

When a finding needs a severity, use `Critical` (act now: production
stability or exposure), `Warning` (degrading or near a threshold) or
`Normal`, each with a one-line reason. Area thresholds are in the
references.

## Gotchas

- **`list_active_jobs`, `active_job_info` and `list_subsystems` rank by
  cumulative `CPU_TIME`**, so jobs that have run for weeks top the list.
  They show where CPU went, not where it goes now.
- **Elapsed figures cover a short interval you do not control.**
  `system_status` resets statistics on every call, and each call can land
  on a different pooled job. On a fresh job the interval is about a
  second, so its `AVERAGE_CPU_UTILIZATION` can read 0. Take two readings
  before calling anything sustained; they are comparable only when
  `meta.job` matches.
- **`memory_pools` returns no faulting columns**, and `system_activity`
  returns one row of system CPU averages, not per-pool data. Read faults
  from `QSYS2.MEMORY_POOL_INFO`.
- **`active_job_info` covers only `QUSRWRK` and `QSYSWRK`.** Use
  `list_active_jobs` for every subsystem or a named one.
- **`stack_info` returns the initial thread only.** Server jobs often work
  on another thread; query `QSYS2.STACK_INFO('<job>', 'ALL')` for all.
- **`get_job_log_entries` returns the 50 newest messages, unfiltered.**
  For older errors or a severity filter, query `QSYS2.JOBLOG_INFO`.
- **Job names are `number/user/name`.** Take them from a `JOB_NAME`
  column. `get_temp_storage` returns the short name, user and number in
  separate columns.
- **`object_lock_info` matches the object's system name**, the ten-
  character name, not a long SQL name.
- **Seeing other users' jobs and job logs takes `*JOBCTL`.** A short job
  list or an empty joblog can be the profile in `meta.ran_as`, not the
  system.
- **`sqlstate_info` needs `QSYS2.SQLSTATE_INFO`**, which some releases
  lack (it fails with `SQL0204` on 7.4). Use `sqlcode_info` and the
  SQLSTATE class.
- **A catalog tool that fails with `SQL0206`** names a column this
  release does not have. Check the view with `list_columns` and write the
  `SELECT` yourself.
- **`system_values` returns numeric values only.** `QSECURITY`,
  `QMAXSIGN` and `QCRTAUT` are character values; read them from
  `QSYS2.SYSTEM_VALUE_INFO`.
- **`run_cl` returns only success or failure.** Command output goes to a
  spooled file. On `RUNTIME_CL_COMMAND_FAILED`, the CPF message is in the
  joblog of the job in `meta.job`.
- **Calls do not share a job.** Each call takes any free job from a pool
  shared by everyone on the connection, so job-scoped CL (`CHGJOB`,
  `ADDLIBLE`, `OVRDBF`) changes a job other callers reuse.

## References

Load a reference with `get_skill_reference("sysadmin", "<file>")`, using
the bare file name.

| File | Load when |
|---|---|
| `job-investigation.md` | A named job, a hung or slow job, a lock, or heavy CPU consumers |
| `performance-triage.md` | "Is the system healthy?", CPU, memory pool, disk or temporary storage questions |
| `ptf-and-cve-assessment.md` | PTF status, outdated or critical groups, or a CVE or security advisory |
| `error-diagnosis.md` | An SQLSTATE, SQLCODE or `CPF`/`MCH` message ID to explain |
| `config-inspection.md` | Reading system values, or before any `run_cl` that changes the system |
