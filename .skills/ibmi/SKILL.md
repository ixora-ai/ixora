---
name: ibmi
description: >-
  Work with an IBM i (AS/400, iSeries) system through Db2 for i SQL and CL:
  explore a library, write and fix SQL, decode SQL0xxx and SQLSTATE errors,
  investigate jobs, job logs and locks, run CL commands safely, and take a
  quick read of system health. Use when the request mentions a library,
  schema, table, file, member, QSYS2 service, job, joblog, lock, CL command,
  system value or *PUBLIC, or asks "what's in library X", "why did this SQL
  fail", "is there a service for Y" or "is the system OK", even when it
  does not say "IBM i".
metadata:
  author: ixora-ai
  version: "0.3.0"
---

# IBM i

Every IBM i tool call runs as the user profile of a stored connection: the
one bound to this agent, or else the caller's default connection
(`meta.via` says which). `meta.ran_as` in each result names that profile and
system, so what you can see and change is what that profile is authorized
for.

## Safety

These rules are fixed. Everything else in this skill is a default you can
adapt.

- **Connections are read-only unless their owner opened them for writes.**
  The default access is `read call`: in `validate_and_run_sql` and
  `run_write_tool`, `SELECT`, `WITH`, `VALUES` and `CALL` run, and anything
  else fails with `PREFLIGHT_READ_ONLY_VIOLATION` or, from the driver,
  SQLSTATE `42505`. Report the refusal and say that a connection owner can
  allow writes with `ixora connections update <name> --option access=all`.
  Do not rewrite the statement to get past the check.
- **`run_tool` runs only one `SELECT`, `WITH` or `VALUES` statement**, on
  every connection. When it refuses a tool with
  `PREFLIGHT_READ_ONLY_VIOLATION`, report that the agent's author must
  declare that tool `security.readOnly: false`; it then runs through
  `run_write_tool`, which asks the user to confirm. A connection's access
  does not change this.
- **CL is outside that floor.** `run_cl` runs the command through
  `QSYS2.QCMDEXC` inside a `SELECT`, so a non-inquiry command runs with
  whatever authority the profile holds. On an agent built for changes,
  `run_cl` runs any command and the user's confirmation prompt is the only
  brake; on any other agent it runs only `DSP`, `RTV`, `PRT` and `CHK`
  verbs and refuses the rest with `PREFLIGHT_READ_ONLY_VIOLATION`.
- **Run CL through `run_cl`**, never as `CALL QSYS2.QCMDEXC(...)` in
  `validate_and_run_sql`, which skips the verb check.
- **Before a destructive or system-wide command** (delete, clear, end,
  authority, system value), show the exact library-qualified command, what
  it affects, whether it persists, and whether it can be undone. Name the
  reversible alternative when one exists, then call the tool. The runtime
  asks the user to approve every `run_cl`, `validate_and_run_sql` and
  `run_write_tool` call, so do not also ask in prose.
- **Refuse a command that changes `QSYS` or another IBM-supplied `Q*`
  library** unless the user confirms that is the intended target.
  Inquiry commands against them are fine.
- **On a write-enabled connection**, count the rows a `DELETE` or `UPDATE`
  predicate matches before running it, and never run either without a
  `WHERE` clause.

## Approach

Ask the system before answering from memory. Column sets and available
services differ by release and Technology Refresh, and the catalog is
authoritative for this system:

| To find | Use |
|---|---|
| IBM SQL services ("is there a service for X?") | `discover_services('%JOB%')` over `QSYS2.SERVICES_INFO` |
| Libraries | `list_schemas`, or `QSYS2.SYSSCHEMAS` (`SYSCATALOGS` lists relational databases, not libraries) |
| Tables, views, columns, DDL | `list_tables`, `list_columns`, `describe` |
| Every object in a library | `TABLE(QSYS2.OBJECT_STATISTICS('MYLIB', '*ALL'))` |
| Who can use an object | `QSYS2.OBJECT_PRIVILEGES` |
| System values | `QSYS2.SYSTEM_VALUE_INFO` |

When a catalog tool fits the question, use it (`list_tools`,
`describe_tool`, then `run_tool`). Otherwise query the QSYS2 service with
`validate_and_run_sql`, after checking its columns: `list_columns` for a
view, `QSYS2.SYSPARMS` for a table function (`ROW_TYPE = 'R'` rows are its
result columns, `'P'` its parameters and defaults).
Bound every read with `FETCH FIRST n ROWS ONLY` or a filter argument.
Conceptual questions ("how does adopted authority work?") go to
`query_web` when the agent has it, not to SQL. Show the SQL or CL you ran
with the answer.

## Gotchas

- **Long names have generated system names**: the first five characters
  plus a five-digit number (`CURRENCY_MASTER` becomes `CURRE00001`). CL,
  locks and object services use the system name. When a table is not
  found, search `TABLE_NAME` and `SYSTEM_TABLE_NAME` in `QSYS2.SYSTABLES`.
- **Qualify every name.** The library list is the pooled job's, not the
  user's. `describe` resolves an unqualified name in `QSYS2`.
- **Calls do not share a job.** Each call takes any free job from a pool
  that everyone using the connection shares. `QTEMP`, overrides,
  `ADDLIBLE`, `SET SCHEMA` and uncommitted work do not carry to your next
  call, and job-scoped CL changes a job that other callers reuse.
- **One statement per call**, at most 10,000 characters. `FINAL TABLE`,
  `NEW TABLE` and `OLD TABLE` wrappers are refused on read-only
  connections.
- **Results are capped.** SQL and catalog tools return at most
  `IBMI_MAX_ROWS` rows (1,000 by default); `list_schemas` and `list_tables`
  return at most 100. A capped result carries `meta.truncated`; narrow the
  filter rather than reporting a partial list as complete.
- **`list_tables` returns tables, views and physical files only.** Aliases
  and logical files need `QSYS2.SYSTABLES` or `OBJECT_STATISTICS`.
- **`validate_sql` is a parse.** It lists referenced objects and returns
  an empty list for invalid SQL too. Errors surface when the statement runs.
- **`run_cl` returns only success or failure.** Display output goes to a
  spooled file, not back to you, so read state through SQL services. On
  `RUNTIME_CL_COMMAND_FAILED`, the CPF message is in the joblog of the job
  named in `meta.job`.
- **`RUNTIME_PROFILE_UNBOUND` and `RUNTIME_CONNECTION_UNAVAILABLE` are
  setup problems.** Relay the fix the message names (for example the
  `ixora agents bind` command) instead of retrying.
- **Missing authority looks like missing data.** `SQL0204` (not found), an
  empty job list or an empty joblog can mean the profile in `meta.ran_as`
  lacks authority. Reading other users' jobs and job logs takes `*JOBCTL`.
- **Table-function defaults hide data.** `QSYS2.JOB_INFO` returns only the
  current user's jobs unless `JOB_USER_FILTER => '*ALL'`, and
  `QSYS2.ACTIVE_JOB_INFO` leaves SQL statement text, client address and
  `QTEMP` size empty unless `DETAILED_INFO => 'ALL'`.
- **SQL reads the first member of a multi-member file.** Reading another
  member needs an alias, which is a write.

## References

Load a reference with `get_skill_reference("ibmi", "<file>")`, using the
bare file name.

| File | Load when |
|---|---|
| `schema-exploration.md` | The user asks what is in a library or schema, or you need tables, keys and relationships you have not seen |
| `sql-discipline.md` | Writing non-trivial SQL, a data change on a write-enabled connection, or a slow query |
| `sql-error-diagnosis.md` | A call returns `SQL_ERROR`, an SQLCODE or an SQLSTATE, or the user pastes one |
| `ibmi-conventions.md` | Naming, library lists, `*PUBLIC` authority or multi-member files are part of the question |
| `job-investigation.md` | Finding a job, reading its joblog, checking locks or its call stack, or explaining why it is slow or stuck |
| `cl-etiquette.md` | Running any CL beyond an inquiry verb |
| `system-triage.md` | "Is the system OK?" or a quick health read before drilling in |
