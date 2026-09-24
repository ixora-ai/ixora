# Config inspection and CL actions

Reading system configuration, and running remediation CL so that the
user approves exactly what will happen.

## System values

For character values or a name pattern, query the view:

```sql
SELECT SYSTEM_VALUE_NAME, CURRENT_NUMERIC_VALUE, CURRENT_CHARACTER_VALUE,
       SHIPPED_DEFAULT_VALUE
FROM QSYS2.SYSTEM_VALUE_INFO
WHERE SYSTEM_VALUE_NAME LIKE 'QPWD%'
ORDER BY SYSTEM_VALUE_NAME
```

State the current value and the shipped default before recommending a
change.

## Running a command

Qualify every object (`FILE(MYLIB/CUSTMAST)`) and every job
(`JOB(123456/DEVUSER/ORDUPD)`).

## Scope and reversibility

| Command | Scope | Undo |
|---|---|---|
| `CHGUSRPRF ... STATUS(*DISABLED)` | One profile | Re-enable at any time |
| `HLDJOB`, `HLDJOBQ` | One job or queue | `RLSJOB`, `RLSJOBQ` |
| `RVKOBJAUT`, `GRTOBJAUT` | One object | Reverse grant or revoke; record the current authority first |
| `CHGSYSVAL` | Every job; some values at next IPL | Set the old value back; record it first |
| `ENDJOB OPTION(*CNTRLD)` | One job, with cleanup | Resubmit the job |
| `ENDJOB OPTION(*IMMED)` | One job, no cleanup; can leave locks and partial updates | None |
| `ENDSBS` | Every job in the subsystem | `STRSBS` |
| `DLTLIB`, `DLTF`, `DLTUSRPRF`, `CLRPFM` | Object and its data | Restore from a save |

Prefer the reversible command and name the destructive one as the
alternative. Use `ENDJOB OPTION(*IMMED)` only after `*CNTRLD` failed or
the job is clearly stuck.

## Before a change

Show this, then call `run_cl`:

```text
Command:     ENDJOB JOB(123456/DEVUSER/ORDUPD) OPTION(*CNTRLD) DELAY(60)
Affects:     one batch job in QBATCH; it gets 60 seconds to finish
Persistence: until the job is resubmitted
Undo:        resubmit the job
Alternative: HLDJOB JOB(123456/DEVUSER/ORDUPD) pauses it instead
```

After the call, report the result. On `RUNTIME_CL_COMMAND_FAILED`, read
the CPF message from the joblog of the job in `meta.job` before
suggesting anything else.
