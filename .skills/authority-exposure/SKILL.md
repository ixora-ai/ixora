---
name: authority-exposure
description: >
  Find what any IBM i user can reach through *PUBLIC authority: libraries
  in the library list open to search-path attacks, user profiles open to
  impersonation (SBMJOB USER, profile swaps), limited-capability users who
  can still run commands or SQL, and database files anyone can read, add
  to, update or delete. Use when the user asks what is exposed to
  *PUBLIC, about library list or CHGSYSLIBL security, who can impersonate
  a profile, who has *ALLOBJ or *SAVSYS, whether LMTCPB(*YES) is
  effective, or asks to lock down vulnerable profiles.
---

# Authority exposure

These catalog tools answer "what can any user on the system reach?". Run
each through `describe_tool`, then `run_tool`.

| Question | Toolset | Start with |
|---|---|---|
| Can the library list be hijacked? | `library_list_all` | `find_vulnerable_libraries`, `check_chgsyslibl_security` |
| Which profiles can anyone impersonate? | `security_all` | `list_user_profiles_vulnerable_to_impersonation` |
| Who can read all Db2 data? | `security_all` | `list_users_who_can_see_all_db2_data` |
| Do limited capabilities hold? | `security_all` | `users_with_limited_capabilities`, `commands_allowed_for_users_with_limited_capabilities` |
| Which files can anyone read or change? | `security_all` | `list_db_files_writable_by_any_user`, `list_db_files_updatable_by_any_user`, `list_db_files_deletable_by_any_user`, `list_db_files_readable_by_any_user` |

Read `exposure-procedures.md` when a question needs follow-up past these
tools: severity factors, cross-checks between domains, the authority each
file operation needs, and SQL for what the tools do not cover.

## Gotchas

- `get_complete_library_list`, `analyze_library_list_security` and
  `find_vulnerable_libraries` read the library list of the job that runs the
  query: the connection's database server job, shaped by its user profile's
  job description and its JDBC `libraries` option. The system portion
  (QSYSLIBL) is the same for every job; other users' user portions come
  from QUSRLIBL and their own job descriptions.
- `find_vulnerable_libraries` flags every *PUBLIC authority other than
  *USE, including *EXCLUDE (safe) and USER DEF (check the individual flags
  with `check_library_security`).
- The writable, updatable and deletable file tools do not check *OBJOPR,
  which each of those operations also needs. Confirm `OBJECT_OPERATIONAL`
  in the returned rows before rating.
- All file tools cover only physical files in libraries *PUBLIC can enter.
- Without *ALLOBJ, *OBJMGT on the object, or the QIBM_DB_SECADM function
  usage, `QSYS2.OBJECT_PRIVILEGES` returns only the caller's own rows, so
  *PUBLIC rows silently drop out. An empty result from a limited profile
  is not a clean result; `meta.ran_as` names the profile that ran the call.
- A *DISABLED profile cannot sign on but can still be the USER of a
  submitted job, so disabling does not remove impersonation risk.
- `list_users_who_can_see_all_db2_data` reads
  `SYSTOOLS.SPECIAL_AUTHORITY_DATA_MART`, a table refreshed only on
  demand. Check its age before trusting it (`exposure-procedures.md`).
  Its refresh tool, `repopulate_special_authority_detail`, is a write:
  on a connection whose access is not `all` it is refused.
- LMTCPB(*YES) restricts the command line only. The same user can still
  run SQL through ODBC/JDBC and call APIs.

## Impersonation lockdown

Lockdown changes authority on production profiles and has no rollback, so
follow this order:

1. Run `list_user_profiles_vulnerable_to_impersonation` and show the
   findings.
2. Run `generate_impersonation_lockdown_commands` and show the GRTOBJAUT
   commands for review.
3. Apply only after the admin approves, in one of two ways; each asks the
   user to confirm:
   - all listed profiles: `run_write_tool("execute_impersonation_lockdown")`
   - a subset: `run_cl(command, read_only=False)` for each approved command
4. Rerun step 1 to confirm the profiles now show *EXCLUDE.

Restoring access means granting *PUBLIC authority again by hand. If a write
is refused because the connection is read-only, report that; do not route
the change through another tool (for example CL `RUNSQL` through `run_cl`)
to get around the connection's access.

On IBM i 7.6 and later, `CHGFCNUSG FCNID(QIBM_RUN_UNDER_USER_NO_AUTH)
USER(profile) USAGE(*DENIED)` stops other users from running jobs as a
high-privilege profile without signing on as it, even when they have *USE
on it. Earlier releases do not have this function usage.
