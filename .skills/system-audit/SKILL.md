---
name: system-audit
description: >
  Assess IBM i security configuration and code-level risk: QSECURITY,
  QPWDLVL and password rules, QCRTAUT, sign-on limits, restore and
  adopted-authority controls, audit settings (QAUDCTL, QAUDLVL), special
  authority distribution, SQL injection in SQL routines and dynamic SQL,
  and wrapped (obfuscated) SQL routines. Use when the user asks for a
  security baseline or posture check, whether system values meet a
  benchmark (CIS, NIST), whether auditing is configured, or to review SQL
  or routines for injection.
---

# System audit

## Configuration baseline

`QSYS2.SECURITY_INFO` returns every security system value in one row, with
typed values, changes pending until the next IPL, and whether QAUDJRN
exists. Run it through `validate_and_run_sql`:

```sql
SELECT * FROM qsys2.security_info
```

Read `baseline-thresholds.md` when you rate these values or the user names a
benchmark. For values the view does not carry (QLMTDEVSSN, for example),
query `QSYS2.SYSTEM_VALUE_INFO` and select both `CURRENT_NUMERIC_VALUE` and
`CURRENT_CHARACTER_VALUE`.

The security agent also has `introspect_security(category)`, which returns
SQL recipes to run through `validate_and_run_sql`. Its `authority` recipe
counts enabled users per special authority. Its `wrapped_procedures`
recipe matches loosely and skips QGPL; prefer the query in `code-review.md`.

## SQL injection and wrapped routines

To test a statement, pass it to `validate_sql`. It parses the text without
running it (no confirmation needed) and lists every object the statement
references. A `FUNCTION` row naming `QSYS2.QCMDEXC`, or any routine the
statement has no reason to call, in text built from user input is an
injection finding.

Read `code-review.md` when reviewing routines on the system: finding
dynamic SQL built from input, reading routine bodies, rating by whose
authority the SQL runs with, and assessing wrapped routines.

## Gotchas

- In `QSYS2.SYSTEM_VALUE_INFO`, numeric system values (QPWDLVL, QPWDMINLEN,
  QPWDMAXLEN, QAUDFRCLVL) are in `CURRENT_NUMERIC_VALUE`, and
  `CURRENT_CHARACTER_VALUE` is NULL for them. `introspect_security`'s
  system value recipes select only the character column, so a NULL there
  does not mean the value is unset. `SECURITY_INFO` has no such gap.
- QSECURITY and QPWDLVL changes take effect at the next IPL.
  `PENDING_SECURITY_LEVEL` and `PENDING_PASSWORD_LEVEL` show a scheduled
  change; report both the current and the pending value.
- QAUDCTL and QAUDLVL values are packed 10-character slots
  (`*NETSECURE*NETTELSVR`), not space-separated words.
- `ALLOW_SECURITY_SYSVAL_CHANGE = 'NO'` means security system values are
  locked in SST. A recommended change needs the lock released there first.
- QCRTAUT applies only to libraries whose CRTAUT is *SYSVAL. Check the
  library before blaming the system value:
  `SELECT create_authority FROM TABLE (QSYS2.LIBRARY_INFO('ACMEDEV'))`.
- QSYS2.QCMDEXC is callable as a scalar function, so a SELECT with no data
  change can still run CL commands.
- IBM wraps many of its own routines in QSYS2, SYSIBM, SYSIBMADM and
  SYSPROC, so wrapped routines there are not findings. Excluding every Q*
  schema also hides QGPL and QUSRSYS, which hold customer code; keep them
  in scope.
