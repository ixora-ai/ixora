# Exposure procedures

Follow-up checks, severity factors and SQL per domain. Use the ones the
question needs. SQL runs through `validate_and_run_sql`.

Contents: Library list · Impersonation and special authorities · Limited
capabilities · Database files · Authority each operation needs

## Library list

A library in the library list that *PUBLIC can add objects to is an
uncontrolled search path element (CWE-427): an object planted there
resolves ahead of the real one for every job that searches *LIBL (system
naming).

- Position matters. The system portion (`get_system_library_list_config`,
  `get_system_library_list_details`) is searched first by every job;
  *PUBLIC *ADD on QSYS itself is the worst case.
- `check_chgsyslibl_security`: CHGSYSLIBL not *EXCLUDE lets a user put a
  library of their own ahead of QSYS in their job. Programs that adopt
  authority and resolve objects through *LIBL then run the planted
  objects with the owner's authority.
- `list_system_libraries_allowing_table_creation` (`security_all`) finds
  system and product libraries where *PUBLIC can create tables.
- New objects in a library get *PUBLIC authority from the library's
  CRTAUT, which is often *SYSVAL (the QCRTAUT system value):
  `SELECT create_authority FROM TABLE (QSYS2.LIBRARY_INFO('ACMEDEV'))`.

Rate an open library in the system portion CRITICAL and one in the user
portion HIGH.

## Impersonation and special authorities

A profile whose *PUBLIC authority is not *EXCLUDE can be the USER of any
user's `SBMJOB` or the target of a profile handle. What that gains depends
on the profile's special authorities, so check both together:

```sql
SELECT p.object_name AS profile_name, p.object_authority AS public_authority,
       u.status, u.no_password_indicator, u.special_authorities,
       u.group_profile_name
  FROM qsys2.object_privileges p
  JOIN qsys2.user_info_basic u ON u.authorization_name = p.object_name
  WHERE p.system_object_schema = 'QSYS'
    AND p.object_type = '*USRPRF'
    AND p.authorization_name = '*PUBLIC'
    AND p.object_authority <> '*EXCLUDE'
    AND p.object_name NOT IN ('QDBSHR', 'QDBSHRDO', 'QDOC', 'QTMPLPD')
    AND u.special_authorities IS NOT NULL
```

- *ALLOBJ or *SECADM on an impersonable profile: CRITICAL (identity
  takeover). Other special authorities: HIGH. None: MEDIUM.
- `SPECIAL_AUTHORITIES` is NULL when the profile has none, and lists the
  profile's own authorities only; its group profile can add more.
- `NO_PASSWORD_INDICATOR = 'NO'` on a service profile means it also accepts
  sign-on, so password guessing is a second route in.
- QDBSHR, QDBSHRDO, QDOC and QTMPLPD are IBM profiles the tools exclude on
  purpose; do not report them.
- On IBM i 7.6 and later, list the profiles already protected from
  impersonation:
  `SELECT user_name, usage FROM qsys2.function_usage WHERE function_id = 'QIBM_RUN_UNDER_USER_NO_AUTH'`.

`list_users_who_can_see_all_db2_data` reads a data mart that is only as
current as its last refresh. Check its age first:

```sql
SELECT refresh_time
  FROM qsys2.systables
  WHERE table_schema = 'SYSTOOLS' AND table_name = 'SPECIAL_AUTHORITY_DATA_MART'
```

If it is stale and the connection cannot refresh it, report its age, or
read current values from `QSYS2.USER_INFO_BASIC` instead (for example
`WHERE special_authorities LIKE '%*ALLOBJ%'`), remembering that source
lists no group-inherited authorities. The admin can refresh it by running
`REFRESH TABLE SYSTOOLS.SPECIAL_AUTHORITY_DATA_MART` outside Ixora.
`repopulate_special_authority_detail` works only on a connection whose
access is `all`, which also opens writes for every other call on that
connection, so do not suggest widening access just for this refresh.

## Limited capabilities

- `commands_allowed_for_users_with_limited_capabilities` returns the
  system-wide ALWLMTUSR(*YES) list, not a per-user list. Any of ADDPFTRG,
  CRTPGM, CRTSRVPGM, SAVOBJ, SAVLIB, CRTDUPOBJ, CPYF, STRSQL, RUNQRY or QSH
  in it defeats the restriction for every limited user.
- `users_with_limited_capabilities` lists LMTCPB(*YES) only. LMTCPB(*PARTIAL)
  users can still run commands from a command line.
- A limited user with special authorities, or with ODBC/JDBC access, is
  limited in name only; LMTCPB does not restrict SQL or API access.

## Database files

- Check write paths (writable, updatable, deletable) before readable ones,
  and group findings by library to show where the exposure concentrates.
- A file that is both updatable and trigger-exposed is a compound finding
  (attack-vectors skill).
- *PUBLIC write, update or delete on business data: HIGH. *PUBLIC read on
  sensitive data (payroll, credentials, configuration): MEDIUM, higher if
  regulated. *PUBLIC *ALL on production data: CRITICAL.

## Authority each operation needs

| Operation | Library | File |
|---|---|---|
| Read | *EXECUTE | *OBJOPR, *READ |
| Insert | *EXECUTE | *OBJOPR, *ADD |
| Update | *EXECUTE | *OBJOPR, *UPD |
| Delete | *EXECUTE | *OBJOPR, *DLT |
| Add a trigger | *EXECUTE | *OBJALTER or *OBJMGT, plus *OBJOPR and *READ |
| Rename | *EXECUTE, *UPD | *OBJMGT |
