# CL etiquette

Running CL through `run_cl` so that the user approves exactly what will
happen. The Safety rules in `SKILL.md` still apply; this file covers when
to use SQL instead, what each kind of command changes, and what to show
before a change.

## Read state with SQL, not CL

The command must fit on one line. `RTV` commands return values into CL
variables and are allowed only inside CL programs, so they fail here;
display commands write to a spooled file. Read state through these
services instead:

| Instead of | Query |
|---|---|
| `WRKACTJOB`, `WRKJOB` | `QSYS2.ACTIVE_JOB_INFO`, `QSYS2.GET_JOB_INFO` |
| `DSPJOBLOG` | `QSYS2.JOBLOG_INFO` |
| `WRKSYSSTS` | `QSYS2.SYSTEM_STATUS`, `QSYS2.MEMORY_POOL_INFO` |
| `DSPSYSVAL` | `QSYS2.SYSTEM_VALUE_INFO` |
| `WRKOBJLCK` | `QSYS2.OBJECT_LOCK_INFO` |
| `DSPOBJAUT` | `QSYS2.OBJECT_PRIVILEGES` |
| `DSPUSRPRF` | `QSYS2.USER_INFO` |
| `WRKOUTQ` | `QSYS2.OUTPUT_QUEUE_ENTRIES` |
| `DSPLOG` | `QSYS2.HISTORY_LOG_INFO` |
| `DSPPTF` | `QSYS2.PTF_INFO` |

Use CL when you need its side effect or a check such as `CHKOBJ`.

## Scope and persistence

| Kind | Examples | Effect |
|---|---|---|
| Job-scoped | `ADDLIBLE`, `CHGCURLIB`, `CHGJOB`, `OVRDBF` | Changes a shared pooled job, not the user's session. Avoid them; qualify names instead. |
| Object | `CRTxxx`, `CHGOBJOWN`, `GRTOBJAUT`, `RVKOBJAUT` | Permanent until changed back |
| User profile | `CHGUSRPRF` | Permanent |
| System-wide | `CHGSYSVAL`, `CHGNETA`, `CHGTCPxxx` | Every job; some values apply only after an IPL |
| Destructive | `DLTxxx`, `CLRxxx`, `RMVxxx` | Permanent; data is gone without a restore |
| Disruptive | `ENDJOB`, `ENDSBS`, `ENDTCPSVR`, `PWRDWNSYS` | Stops work until someone restarts it |

## Before a change

Show the command, then call `run_cl`; the confirmation prompt follows.
If `run_cl` refuses it with `PREFLIGHT_READ_ONLY_VIOLATION`, this agent
runs only inquiry commands: give the user the command to run instead. Choose the less destructive option for any
parameter the user did not specify, name it, and mention the other in one
line.

```text
Command:     DLTUSRPRF USRPRF(OLDUSER) OWNOBJOPT(*CHGOWN ADMIN)
Affects:     user profile OLDUSER; its objects move to ADMIN
Persistence: permanent
Undo:        none; recreate the profile to reverse it
Alternative: CHGUSRPRF USRPRF(OLDUSER) STATUS(*DISABLED) keeps everything
```

| Request | Reversible alternative |
|---|---|
| `DLTUSRPRF` | `CHGUSRPRF ... STATUS(*DISABLED)` |
| `ENDJOB OPTION(*IMMED)` | `ENDJOB OPTION(*CNTRLD)` first; `*IMMED` skips cleanup and can leave locks and partial updates |
| `CLRPFM`, `DLTF` | Confirm a current save exists, or copy the data first |
| `RVKOBJAUT` | Record the current authority from `QSYS2.OBJECT_PRIVILEGES` so it can be granted back |
| `CHGSYSVAL` | Record the current value from `QSYS2.SYSTEM_VALUE_INFO` first |

After the call, report success, or the CPF message from the joblog on
failure.
