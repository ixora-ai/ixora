# Examples

Each folder below holds one complete `ixora/v3` manifest: an `agent.yaml` (or a `team.yaml`) and the files it names, such as `instructions.md` and tool files. An agent manifest declares the databases it uses under `sources:`, and each source has a type. A source of `type: ibmi` runs inside the Ixora API over Mapepire. Every other type, such as `postgres`, `mysql` or `sqlite`, runs through MCP Toolbox for Databases, which the API starts for the agent. One agent can have several sources, of the same type or of different types.

The source types `ibmi`, `postgres`, `mysql` and `sqlite` have been run end to end against real databases. The other source types of MCP Toolbox for Databases load and render, but they have not been run against a real database, so they are not verified.

## The folders

| Folder | What it holds |
|---|---|
| [toolbox](toolbox) | Agents for Postgres, MySQL and SQLite that run on the demo stack in `dev/ixora-tb`, two agents that combine sources of different types, an IBM i agent with an inline source, and a team. Start here for any database other than IBM i. Its [README](toolbox/README.md) applies and runs each one. |
| [ibmi-agents](ibmi-agents) | The four general IBM i agents (a generalist, a security agent, a system administration agent and a knowledge agent) and `ibmi-team`, a team that routes requests to them. Its [README](ibmi-agents/README.md) says what each agent needs from the instance and in which order to apply the agents and the team. |
| The ten folders in the table below | Small IBM i agents, each built for one task. |

### Small IBM i agents

Each of these agents has one source, `system`, of `type: ibmi`. Every one except `ops-log` is read-only. They read IBM i SQL services (`QSYS2`, `SYSTOOLS`) or the Db2 for i sample database (schema `SAMPLE`), so they run on any IBM i.

| Example | What it answers | Tools |
|---|---|---|
| [daily-health](daily-health) | Is the system healthy right now? | `performance`, `daily_health` toolsets |
| [job-monitor](job-monitor) | Which jobs are stuck, and what do the operator messages say? | `job_management`, `message_queue` toolsets |
| [ptf-report](ptf-report) | Which PTF groups are out of date? | `ptf_management` toolset |
| [security-audit](security-audit) | What can any user reach through `*PUBLIC` authority? | `security_vulnerability_assessment`, `library_list_security` toolsets, `authority-exposure` skill |
| [db-performance](db-performance) | Which queries are heavy, and what guardrails are set? | `db_performance`, `db_application` toolsets |
| [storage-watcher](storage-watcher) | Is any ASP, disk, or job over its storage threshold? | `storage_management` toolset |
| [employee-directory](employee-directory) | Who is this employee, and what are they working on? | `employee_information`, `project_management` toolsets |
| [salary-analyst](salary-analyst) | How is each role paid, and who is paid out of line? | Custom SQL tools in `tools/salary.yaml` |
| [cve-advisor](cve-advisor) | Which IBM i security bulletins is this system missing fixes for? | `ptf_management` toolset, built-in `web` toolkit |
| [ops-log](ops-log) | What was logged recently? Add an entry. | Custom SQL tools: a read tool and a write tool that calls a stored procedure and pauses for approval. Run `setup.sql` on the IBM i first. |

The `employee-directory` and `salary-analyst` examples need the `SAMPLE` schema. Create it on the IBM i with `CALL QSYS.CREATE_SQL_SAMPLE('SAMPLE')`.

## Apply and run an example

You need an Ixora instance that you are signed in to with the `ixora` CLI, and a stored connection for each source the example declares. A source that names a stored connection is written as `{type, connection: <name>}`. To add a connection, use `ixora connections add`; for example, this command stores a connection to an IBM i:

```bash
ixora connections add acmedev --type ibmi --host acmedev.example.com --user DEVUSER
```

The command asks for the password, which the instance keeps in its vault, and asks you to trust the certificate the IBM i presents. `ixora connections add --help` shows the options for the other types, such as `--database` for Postgres and MySQL.

The small IBM i agents name the connection `acmedev`. If your connection has another name, map the source to it with `--connection <source>=<name>` when you apply. Run these commands from the root of this repository:

```bash
ixora agents diff examples/daily-health --connection system=<your-connection>
ixora agents apply examples/daily-health --connection system=<your-connection>
ixora agents run daily-health 'Is the system healthy right now?'
```

`agents diff` shows what an apply would change and writes nothing. `agents apply` stores the agent as a new version, and the agent can run at once. The same three commands work for every agent example; an agent with several sources takes one `--connection` option for each source you map. A team manifest is applied with `ixora teams apply <folder>` once its member agents are applied.

To try an example under another id, change `id:` in its `agent.yaml` before you apply it.
