# Example agents

Each folder is a complete agent manifest: `agent.yaml` plus the files it names. Every example in the table except `ops-log` is read-only. Each reads IBM i SQL services (`QSYS2`, `SYSTOOLS`) or the Db2 for i sample database (schema `SAMPLE`), so it runs on any IBM i.

| Example | What it answers | Tools |
|---|---|---|
| [daily-health](daily-health) | Is the system healthy right now? | `performance`, `daily_health` toolsets |
| [job-monitor](job-monitor) | Which jobs are stuck, and what do the operator messages say? | `job_management`, `message_queue` toolsets |
| [ptf-report](ptf-report) | Which PTF groups are out of date? | `ptf_management` toolset |
| [security-audit](security-audit) | What can any user reach through *PUBLIC authority? | `security_vulnerability_assessment`, `library_list_security` toolsets, `authority-exposure` skill |
| [db-performance](db-performance) | Which queries are heavy, and what guardrails are set? | `db_performance`, `db_application` toolsets |
| [storage-watcher](storage-watcher) | Is any ASP, disk, or job over its storage threshold? | `storage_management` toolset |
| [employee-directory](employee-directory) | Who is this employee, and what are they working on? | `employee_information`, `project_management` toolsets |
| [salary-analyst](salary-analyst) | How is each role paid, and who is paid out of line? | Custom SQL tools in `tools/salary.yaml` |
| [cve-advisor](cve-advisor) | Which IBM i security bulletins is this system missing fixes for? | `ptf_management` toolset, built-in `web` toolkit |
| [ops-log](ops-log) | What was logged recently? Add an entry. | Custom SQL tools: a read tool and a write tool that calls a stored procedure. Run `setup.sql` first. |

The [ibmi-agents](ibmi-agents) folder holds the four agents that used to be built into Ixora (a generalist, a security agent, a sys admin agent and a knowledge agent), and its [README](ibmi-agents/README.md) says what each one needs from the instance.

The [toolbox](toolbox) folder holds `ixora/v3` agents that carry their own database sources, for Postgres, MySQL, SQLite and IBM i; see [toolbox/README.md](toolbox/README.md).

The `employee-directory` and `salary-analyst` examples need the `SAMPLE` schema. Create it on IBM i with `CALL QSYS.CREATE_SQL_SAMPLE('SAMPLE')`.

## Apply and run one

From the root of this repository, with an Ixora instance you are signed in to and the stored connection each example's `sources:` names (`acmedev`):

```bash
ixora agents apply examples/daily-health
ixora agents run daily-health 'Is the system healthy right now?'
```
