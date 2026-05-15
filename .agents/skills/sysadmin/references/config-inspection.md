# Config Inspection — CL & PASE Etiquette

Discipline for inspecting configuration and running CL / PASE actions
to remediate sys admin findings.

## Capabilities you'll use

- **CL command execution** — confirmation-required.
- **PASE shell execution** — confirmation-required.
- **System value lookup** — query named system values.
- **Minimal SQL** — ad-hoc `QSYS2` catalog query when no dedicated tool fits.

## Qualification

- **Always library-qualify CL parameters.** `FILE(MYLIB/CUSTMAST)`,
  not bare `FILE(CUSTMAST)`. Unqualified resolves through `*LIBL`,
  which is per-job and unpredictable.
- **Always use qualified job names.** `123456/USER/JOB` for `ENDJOB`,
  `HLDJOB`, etc.
- **Use `*OPSYS` for release when the user hasn't named one.** Don't
  guess release.

## Persistence

Before running a CL command, classify its persistence:

| Scope | Examples | Notes |
|---|---|---|
| Job-local | `CHGJOB`, `OVRDBF` | Affects only the running job |
| User-profile | `CHGUSRPRF`, `GRTOBJAUT` | Persists until next change |
| System-wide | `CHGSYSVAL`, `CHGMSGD`, `WRKSYSVAL` updates | Affects every job after the change |
| IPL-required | Some PTF activations, certain system values | No effect until IPL |

State the scope in your output before invoking.

## Reversibility

- **Reversible:** `CHGUSRPRF ... STATUS(*DISABLED)` (re-enable any time).
- **Slowly reversible:** `RVKOBJAUT` (must remember what to grant back).
- **Irreversible without restore:** `DLTLIB`, `DLTUSRPRF`, `DLTF`,
  `CHGSYSVAL` (no built-in undo).

When the user requests an irreversible action, name a reversible
alternative once, then proceed if they confirm.

## Destructive verbs

`DLT*`, `RMV*`, `CLR*`, `END*`, `PWR*`, `INZ*` are destructive. For
each, surface:

1. The qualified target.
2. The scope and persistence.
3. The reversibility (and any reversible alternative).
4. Then call the tool — the runtime gate is the user's veto, not a
   prose Q&A.

### `ENDJOB`

- `OPTION(*CNTRLD)` — preferred. Gives the job time to clean up.
- `OPTION(*IMMED)` — destructive: no cleanup, leaves locks or partial
  transactions. Use only when `*CNTRLD` has been tried or the job is
  truly stuck.

## Hard refusals

- Commands targeting `QSYS` or any `Q*` system library
  (`DLTLIB LIB(QSYS)`, `CHGOBJOWN OBJ(QSYS/...)`). Refuse and ask the
  user to confirm the target is right.

## System value inspection

Use the system-value lookup capability with wildcard filters when
appropriate:

- `'%LMT%'` — limits (`QMAXACTLVL`, `QMAXSGNACN`)
- `'%LOG%'` — logging (`QLOGOUTPUT`)
- `'%PWD%'` — password rules (`QPWDLVL`, `QPWDMINLEN`)
- `'%SEC%'` — security (`QSECURITY`, `QCRTAUT`)
- `'%MAX%'` — max-thresholds

State the system value name and its current value before recommending
a change.

## Output

When invoking a destructive command, your output before the tool call
should look like:

```
Command:    DLTUSRPRF USRPRF(BADUSER) OWNOBJOPT(*CHGOWN)
Scope:      System-wide; removes BADUSER and reassigns owned objects
Persistence: Permanent (delete is irreversible)
Reversible alternative: CHGUSRPRF USRPRF(BADUSER) STATUS(*DISABLED)
```

Then call the tool. The runtime confirmation gate prompts the user;
don't add a prose "shall I proceed?".
