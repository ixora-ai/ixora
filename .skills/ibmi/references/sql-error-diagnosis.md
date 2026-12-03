# SQL error diagnosis

Explaining and fixing a failed SQL call, from a tool result or from an
error the user pastes.

## Read the envelope first

The `error.code` prefix says where the call failed:

| Prefix | Meaning | What to do |
|---|---|---|
| `PREFLIGHT_*` | The toolkit refused the call before it reached the IBM i | Fix the call (arguments, one statement, read-only rules); the SQL itself was not judged |
| `SQL_ERROR` | Db2 rejected the statement | `error.details.sql_state` and `error.details.sql_rc` (the SQLCODE) identify the failure |
| `RUNTIME_*` | Connection, binding, timeout or CL failure | Not an SQL problem; report it with the message's fix |

## Get the full message

`SYSTOOLS.SQLCODE_INFO` returns the message text and its cause and
recovery text:

```sql
SELECT MESSAGE_ID, MESSAGE_TEXT, MESSAGE_SECOND_LEVEL_TEXT
FROM TABLE(SYSTOOLS.SQLCODE_INFO(-204)) X
```

`&1`, `&2` in the text are substitution tokens. Fill them from the error
message you have (object name, library, type).

## Frequent codes

| SQLCODE | SQLSTATE | Usual cause | Fix |
|---|---|---|---|
| -204 | 42704 | Unqualified name, long name used where the system name exists (or the reverse), quoted name with the wrong case, or no authority to the object | Qualify the name; search `TABLE_NAME` and `SYSTEM_TABLE_NAME` in `QSYS2.SYSTABLES`; check `QSYS2.OBJECT_PRIVILEGES` |
| -206 | 42703 | Column does not exist on this release | `list_columns`, then rewrite |
| -104, -199 | 42601 | Token not valid: syntax from another database | Rewrite in Db2 for i syntax |
| -182 | 42816 | Date arithmetic without a unit, or a malformed date string | Use labeled durations (`- 90 DAYS`) |
| -302, -404 | 22xxx | Value too long or wrong type for the column | Compare with `list_columns` lengths and types |
| -551 | 42501 | The profile in `meta.ran_as` lacks authority | Report it; the user needs a grant or another connection |
| -803 | 23505 | Duplicate key | Look up the existing row |
| -407 | 23502 | NULL into a `NOT NULL` column | Supply the value or the column default |
| -530 | 23503 | Foreign key has no parent row | Insert the parent first |
| -911, -913 | 40001, 57033 | Deadlock or lock timeout | Find the holder (`job-investigation.md`) |
| -7008 | 55019 | Object not valid for the operation, often an unjournaled file under commitment control | Report it; journaling is a change the user makes |
| -99999 | 42505 | The connection is read-only | See the Safety rules in `SKILL.md` |
| -438 | varies | An SQL routine or trigger raised the error with `SIGNAL` | Read the routine: `ROUTINE_DEFINITION` in `QSYS2.SYSROUTINES` |
| -901 | 58004 | Internal error wrapping another failure | Read the joblog for the real cause |

A positive SQLCODE is a warning; `+100` means no rows. When only the
SQLSTATE is known, its class narrows the category:

| Class | Category |
|---|---|
| 01 | Warning |
| 02 | No data |
| 22 | Data exception (conversion, overflow, bad date) |
| 23 | Constraint violation |
| 24 | Invalid cursor state |
| 38 | Error raised by an external routine |
| 40 | Transaction rolled back (deadlock) |
| 42 | Syntax or access rule violation, including authority |
| 55 | Object not in the required state |
| 57 | Resource not available (lock timeout) |
| 58 | System error |

## When the message is not enough

The statement ran in a pooled server job. Its joblog often holds the
preceding, more specific message: read `QSYS2.JOBLOG_INFO` for the job in
`meta.job`, severity 30 and up (the query is in `job-investigation.md`).
For errors from the user's own application, ask for the job name or the
full message text instead of guessing.

## Output

Lead with the code, the SQLSTATE and the most likely cause in one line,
then the statement that failed, the specific fix, and, when the cause is
still open, the next check to run.
