---
name: attack-vectors
description: >
  Investigate IBM i privilege escalation paths: trigger attacks, rename
  (view substitution) attacks, programs that adopt owner authority, and
  *PUBLIC access to the commands attackers use (ADDPFTRG, CRTPGM, SAVOBJ,
  CPYF). Use when the user asks how an exposure could be exploited, whether
  a finding escalates to *ALLOBJ-level access, about USRPRF(*OWNER) or
  DYNUSRPRF programs, or to chain authority findings into an attack path.
---

# Attack vectors

This skill turns authority weaknesses into escalation paths and rates the
path. The tools below are catalog tools in the `security_all` toolset; run each
through `describe_tool`, then `run_tool`.

| Vector | Tool | What it flags |
|---|---|---|
| Trigger attack | `list_db_files_exposed_to_trigger_attack` | Physical files where *PUBLIC has *READ and *OBJOPR plus *OBJALTER or *OBJMGT |
| Rename attack | `list_files_exposed_to_rename_attack` | Physical files with *PUBLIC *OBJMGT and *OBJOPR, in a library where *PUBLIC has *EXECUTE and *UPD |
| Adopted authority | `list_adopted_authority_programs_with_public_access` | USRPRF(*OWNER) programs whose *PUBLIC authority is not *EXCLUDE or *AUTL |
| Attack commands | `list_public_authority_on_attack_vector_commands`, then `check_command_audit_settings` | *PUBLIC authority and object auditing on ADDPFTRG, CRTPGM, CRTSRVPGM, SAVOBJ, SAVLIB, CRTDUPOBJ, CPYF |

Read `attack-procedures.md` when a vector needs more than its first tool call:
it has the follow-up checks that set severity, working SQL, and the
remediation commands to offer when the admin asks.

## Gotchas

- A trigger program runs in the job that touched the file, as that job's user
  and with any authority adopted higher in the call stack. The escalation
  comes from whoever touches the file next (a *SECOFR job, an
  adopted-authority program), not from the profile that added the trigger.
- Adding a trigger needs *OBJALTER or *OBJMGT on the file, so either flag is
  enough. ADDPFTRG and SQL `CREATE TRIGGER` both work.
- After a rename attack, a view under the original table name can call any
  function in its WHERE clause, so every query of the "table", including
  read-only ones, runs the attacker's code while returning normal rows.
- SQL routines and programs built with SQL naming default to
  USRPRF(*OWNER), and can run dynamic SQL as the owner too, without anyone
  choosing it. Read `USER_PROFILE` and `SQL_DYNAMIC_USER_PROFILE` from
  `QSYS2.PROGRAM_INFO` rather than inferring from source.
- `QSYS2.SWAP_DYNUSRPRF` toggles the dynamic user profile; it does not set
  *USER. On a program already at *USER it switches to *OWNER. Check the
  current value before recommending it.
- The tools look only at physical files in libraries *PUBLIC can enter
  (trigger, rename) and skip Q* and SYS* libraries (adopted authority).
  Views, logical files and IBM libraries need your own SQL.
- Without *ALLOBJ, *OBJMGT on the object, or the QIBM_DB_SECADM function
  usage, `QSYS2.OBJECT_PRIVILEGES` returns only the caller's own rows, so
  objects silently drop out of these tools. An empty result from a limited
  profile is not a clean result; `meta.ran_as` names the profile that ran the
  call.
- `QSYS2.PROGRAM_INFO` reads every program it is asked about. Unfiltered, it
  can run past the tool timeout (30 seconds by default); filter by library.

## Compound patterns

These combinations are worse together than apart. When findings form one,
name the chain and rate the chain rather than its parts.

| Chain | Ingredients | Result |
|---|---|---|
| Identity takeover | A profile whose *PUBLIC authority is not *EXCLUDE, and that profile has *ALLOBJ or *SECADM | Any user runs `SBMJOB ... USER(profile)` and acts as it |
| Library list and trigger | *PUBLIC *ADD or *CHANGE on a library early in the library list; CHGSYSLIBL not *EXCLUDE | A shadow file with a trigger resolves ahead of the real one under *LIBL (system naming) |
| Trigger and adopted authority | A trigger-exposed file that an adopted-authority program uses | The trigger runs with the program owner's authority |
| Rename and view substitution | A rename-exposed file in a library applications query | A view under the original name runs code on every query |
| SQL injection and QCMDEXC | Dynamic SQL built from input in a routine that runs dynamic SQL as its owner | CL commands run as the owner (see the system-audit skill) |
| Exposed service account | A service profile with *PUBLIC *USE and a password (not *NOPWD) | An impersonation target that also accepts sign-on |

Impersonation findings come from the authority-exposure skill; injection
findings come from system-audit.
