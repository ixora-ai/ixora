# CL and PASE etiquette

Safe invocation patterns for CL commands and PASE shell actions. Load
when the task involves running a CL command, executing a shell action
on the host, or invoking the PASE environment.

Tool names vary by runtime; this reference describes the **capabilities**.
Bind each to whatever your runtime exposes.

## CL and PASE — two capabilities, both confirmation-required

You have two system-action capabilities, both **confirmation-required**:

- **CL execution** — run an IBM i CL command. Read-only verbs (DSP*,
  RTV*, PRT*, CHK*) are typically allowed; everything else gets a
  confirmation gate.
- **PASE execution** — run a shell command in IBM i PASE. May be
  disabled in your deployment.

For SQL-mediated CL invocation (when scripting a query that needs to
issue CL inline), use `QSYS2.QCMDEXC`:

```sql
CALL QSYS2.QCMDEXC('DSPLIB LIB(MYLIB)');
```

`QCMDEXC` takes a CL command string and runs it as if typed at the
command line. Output goes to the job's spool / joblog, not back as SQL
results.

## Rule 1: always library-qualify

Never rely on `*LIBL` for CL parameters. Always qualify:

```
✓ DSPFD FILE(MYLIB/CUSTMAST)
✗ DSPFD FILE(CUSTMAST)
```

Same applies to `QCMDEXC`:
```sql
CALL QSYS2.QCMDEXC('CHGOBJOWN OBJ(MYLIB/CUSTMAST) OBJTYPE(*FILE) NEWOWN(NEWUSER)');
```

Unqualified parameters resolve through the calling job's `*LIBL`, which
may not include the library you mean. The result is either a "not
found" error or — worse — silently operating on the wrong object in a
different library.

## Rule 2: persistence — know what stays

Some CL commands change state that persists beyond the call:

| Command | Scope | Persists |
|---|---|---|
| `ADDLIBLE` | Current job | Until job ends |
| `CHGCURLIB` | Current job | Until job ends |
| `CHGJOB` | Current job | Until job ends |
| `CHGSYSVAL` | **System-wide** | Permanent until next change |
| `CHGUSRPRF` | The user profile | Permanent |
| `CRTLIB` / `CRTOBJ` | The object | Permanent |
| `DLT*` / `CLR*` | The object | Permanent (data loss) |
| `ENDJOB` / `ENDSBS` | Targeted job/subsystem | Until manually restarted |

For job-scoped changes (`ADDLIBLE`, `CHGCURLIB`, `CHGJOB`), the change
only affects the *single* job that ran the command. When invoking via
`QCMDEXC` from an SQL connection, the change applies to that
connection's job — the user's other connections aren't affected.

For system-wide changes (`CHGSYSVAL`, anything that touches `QSYS*`
system values), assume **immediate and global** impact. Always confirm
with the user before running.

## Rule 3: destructive verbs — surface, don't refuse

This is the policy that matters most. **Your job is to propose, not to
gate.** When a user asks for a destructive or disruptive CL command,
the discipline is to surface the command + its scope + its
reversibility, then let the **runtime's confirmation mechanism** decide
whether to invoke. Refusing outright is wrong — it forces the user to
work around you.

Verbs that always require explicit pre-confirmation surfacing:

- **Destructive**: `DLT*` (DLTLIB, DLTF, DLTUSRPRF, DLTSPLF, …),
  `CLR*` (CLRPFM, CLROUTQ, CLRJOBQ, …)
- **Disruptive**: `ENDJOB`, `ENDSBS`, `ENDTCP*`, `PWRDWNSYS`
- **Privilege-changing**: `CHGUSRPRF`, `GRTOBJAUT`, `RVKOBJAUT`,
  `CHGAUT`, `CHGOWN`
- **System-wide config**: `CHGSYSVAL`, `CHGNETA`, `CHGTCP*`
- **Anything to QSYS or any `Q*` library** — these are IBM system
  libraries; modifying them is almost always wrong. **This one** is
  the only category where outright refusal is appropriate, because
  the result is almost certainly catastrophic and outside what the
  user actually intends.

Your CL/PASE capabilities are already confirmation-required at the
runtime layer. The discipline is **what to surface before the
confirmation prompt**:

1. The exact command that will run (library-qualified)
2. What it will affect (object, scope, persistence)
3. Whether it's reversible
4. Any reversible alternative the user might prefer (e.g.,
   `CHGUSRPRF ... STATUS(*DISABLED)` instead of `DLTUSRPRF`)

A good pre-confirmation surfacing looks like:

> About to run:
> ```
> DLTUSRPRF USRPRF(OLDUSER) OWNOBJOPT(*DLT)
> ```
>
> - **Scope**: user profile `OLDUSER` and all objects owned by them
> - **Persistence**: permanent
> - **Reversibility**: none — owned objects are deleted, not
>   transferred. If you want to keep their objects, run with
>   `OWNOBJOPT(*CHGOWN <new-owner>)` instead.
>
> Confirm to proceed.

Then invoke the CL capability. The runtime gate will pause for the
user's approval — that's how the confirmation actually happens, not by
you refusing.

## PASE — the AIX-compatible shell

PASE is the AIX runtime layered on IBM i. Your PASE capability runs in
that environment.

What lives there:
- A POSIX shell (`/usr/bin/sh` by default; `bash` and `qsh` also available)
- IFS file system (paths like `/home/user/file.txt`, NOT `MYLIB/MYFILE`)
- Standard Unix utilities: `ls`, `grep`, `awk`, `find`, `tar`, `curl`, …
- A pipe to `system` for running CL: `system 'DSPLIB LIB(MYLIB)'`

Gotchas:
- **No PATH by default** in some PASE invocations — commands may need
  absolute paths (e.g., `/QOpenSys/pkgs/bin/yum`). If a bare command
  fails, retry with the absolute path.
- **Working directory** — PASE jobs default to `/home/<user>` or `/`.
  If a command needs a specific directory, use `cd /path && command`
  in one invocation.
- **Environment isolation** — each PASE call runs in a fresh shell;
  exported variables don't carry to the next call. Combine setup and
  use in one command.
- **CCSID translation** — files in the IFS may be tagged with various
  encodings (819 = ISO-8859-1, 1208 = UTF-8, etc.). When in doubt,
  check with `Qp2cp` or `iconv`.
- **Line endings** — files written by RPG/COBOL often have CRLF or
  EBCDIC line endings. Convert with `dos2unix` if processing in PASE.

## When to use which

| Goal | Use |
|---|---|
| Quick CL command, no result needed back | CL capability |
| CL command whose output you want to capture (limited; CL doesn't return data structures) | `QSYS2.QCMDEXC` via SQL, then query the affected catalog views |
| Unix-style scripting, file manipulation in IFS, ad-hoc shell pipelines | PASE capability |
| Reading IBM i system state | SQL query against `QSYS2.*` services — don't shell out to CL when an SQL service exists |

The default should be **SQL services first**. Most state-inspection
that old-school CL commands do (`WRKACTJOB`, `WRKSYSACT`, `DSPSYSVAL`,
`WRKOUTQ`) has a modern equivalent in `QSYS2.*` views and table
functions. Use CL when you actually need a side effect.

## Output

For any system action:

1. State the goal in one line
2. Show the exact command (qualified)
3. Explain scope, persistence, reversibility
4. Invoke — the runtime's confirmation prompt does the gating
5. After the action, surface the result (joblog message ID + text for
   CL, exit code + stdout/stderr for PASE)
