# Attack vector procedures

Follow-up checks, severity factors and SQL for each vector. Pick the checks
the user's question needs; none of them is mandatory. SQL runs through
`validate_and_run_sql`; replace `ACMEDEV` with the library under review.

Contents: Trigger attack · Rename attack · Adopted authority · Attack
commands · Remediation

## Trigger attack

Checks that set severity:

- Who touches the exposed file. A file updated by adopted-authority programs
  (`list_adopted_authority_programs_with_public_access`, same library) or by
  jobs running as powerful profiles turns exposure into escalation.
- Whether a trigger is already there. A recent trigger on an exposed file,
  or one whose program lives in a user library, needs an explanation:

  ```sql
  SELECT trigger_schema, trigger_name, event_object_table, action_timing,
         event_manipulation, enabled, trigger_program_library,
         trigger_program_name, created, trigger_definer
    FROM qsys2.systriggers
    WHERE event_object_schema = 'ACMEDEV'
    ORDER BY created DESC
  ```

- Whether it would be seen: CO entries for new trigger programs and CD
  entries for ADDPFTRG (audit-journal-analysis skill).

Rate an exposed file HIGH on its own and CRITICAL when an adopted-authority
program or a *ALLOBJ job updates it. A disabled owner profile does not lower
the rating: the trigger runs as whoever touches the file.

## Rename attack

The attacker renames the table, then creates a view with the original name
whose WHERE clause calls a function (QCMDEXC, or an external function that
runs any command). Checks:

- Whether applications query the library by name. An exposed file nobody
  reads is a finding; one the application reads is a live path.
- Whether a substitution already happened. Views that call functions
  outside IBM schemas, or QCMDEXC, are the signature:

  ```sql
  SELECT view_schema, view_name, object_schema, object_name
    FROM qsys2.sysviewdep
    WHERE view_schema = 'ACMEDEV'
      AND object_type = 'FUNCTION'
      AND (object_name = 'QCMDEXC'
           OR (object_schema NOT LIKE 'Q%' AND object_schema NOT LIKE 'SYS%'))
  ```

  OM entries (renames) in the same library confirm it.

Rate CRITICAL: the attack runs arbitrary commands with the authority of
every user who queries the table.

## Adopted authority

The tool lists USRPRF(*OWNER) programs *PUBLIC can call. What sets severity
is what the owner can do, and whether dynamic SQL also runs as the owner:

```sql
SELECT p.program_name, p.object_type, p.program_owner,
       u.special_authorities, p.user_profile, p.sql_dynamic_user_profile
  FROM qsys2.program_info p
  LEFT JOIN qsys2.user_info_basic u ON u.authorization_name = p.program_owner
  WHERE p.program_library = 'ACMEDEV'
    AND (p.user_profile = '*OWNER' OR p.sql_dynamic_user_profile = '*OWNER')
  ORDER BY p.program_name
```

- Owner has *ALLOBJ: CRITICAL. Other special authorities (*SECADM,
  *SAVSYS, *SERVICE): HIGH. None: MEDIUM, raised if the owner owns
  sensitive data.
- `SPECIAL_AUTHORITIES` shows the owner's own authorities only; a group
  profile can add more (`GROUP_PROFILE_NAME`).
- `SQL_DYNAMIC_USER_PROFILE = '*OWNER'` makes injected SQL run as the owner.
  Review those routines with the system-audit skill.
- `QUSEADPAUT` (`SELECT use_adopted_authority FROM qsys2.security_info`)
  set to *NONE lets any user create programs that use adopted authority
  from their callers.

## Attack commands

- Pass the commands to check as an array:
  `run_tool("check_command_audit_settings", {"command_names": ["ADDPFTRG", "CRTPGM", "SAVOBJ"]})`.
- *PUBLIC *USE on CPYF, CRTDUPOBJ, CRTPGM, CRTSRVPGM, SAVOBJ and SAVLIB is
  usually IBM's shipped value, so report it as unhardened rather than as a
  change. ADDPFTRG and CHGSYSLIBL at anything other than *EXCLUDE deserve
  more attention.
- SAVOBJ and SAVLIB still need *OBJEXIST on the objects or *SAVSYS, so
  their exposure depends on who holds those.
- An OBJECT_AUDIT of *NONE leaves no trail, and object auditing records only
  when QAUDCTL includes *OBJAUD.

## Remediation

Offer these only when the admin asks, as commands for review. Each runs
through `run_cl(command, read_only=False)`, which asks the user to confirm.

| Finding | Command |
|---|---|
| Trigger- or rename-exposed file | `RVKOBJAUT OBJ(ACMEDEV/ORDERS) OBJTYPE(*FILE) USER(*PUBLIC) AUT(*OBJALTER *OBJMGT)` |
| Adopting program | `GRTOBJAUT OBJ(ACMEDEV/ORDPGM) OBJTYPE(*PGM) USER(*PUBLIC) AUT(*EXCLUDE)` |
| Dynamic SQL as owner | `CALL QSYS2.SWAP_DYNUSRPRF('ACMEDEV', 'ORDPGM', '*PGM')` through `validate_and_run_sql`, only when `SQL_DYNAMIC_USER_PROFILE` is *OWNER (it toggles) |
| Unaudited command | `CHGOBJAUD OBJ(QSYS/ADDPFTRG) OBJTYPE(*CMD) OBJAUD(*ALL)` |
| Exposed command | `GRTOBJAUT OBJ(QSYS/ADDPFTRG) OBJTYPE(*CMD) USER(*PUBLIC) AUT(*EXCLUDE)` |

The lasting fix for SQL routines is an explicit `SET OPTION USRPRF = *USER,
DYNUSRPRF = *USER` (or *OWNER where adoption is intended) and a rebuild.
Revoking *PUBLIC from a shipped command can break jobs that use it; check
CD entries for who runs it first.
