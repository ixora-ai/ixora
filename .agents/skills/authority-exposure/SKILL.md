---
name: authority-exposure
description: >
  Investigation procedures for IBM i authority exposure: library list security,
  user profile impersonation, limited capabilities bypass, and *PUBLIC authority
  on database files. Load when investigating "what's exposed?" questions —
  who has too much access, which files are publicly readable/writable, and
  whether library list configuration is secure.
---

# Authority & Access Exposure

Procedures for detecting *PUBLIC authority exposure across libraries, user profiles,
and database files. These investigations answer: "What is exposed to any user on
the system?"

## 1. Library List Security

**Toolset:** `library_list_all`

**Configuration inspection:**
- `get_system_library_list_config` — current QSYSLIBL system value entries
- `get_system_library_list_details` — detailed attributes of each system library
- `get_user_library_list_config` — current QUSRLIBL system value entries
- `get_complete_library_list` — full resolved library list for the current job

**Security analysis:**
- `check_chgsyslibl_security` — is CHGSYSLIBL properly secured (*EXCLUDE for *PUBLIC)?
- `analyze_library_list_security` — comprehensive *PUBLIC authority check across all libraries
- `find_vulnerable_libraries` — libraries with *PUBLIC authority stronger than *USE
- `check_library_security` — detailed authority for a specific library

**Investigation procedure:**
1. Start with `get_system_library_list_config` to see the current list
2. Use `find_vulnerable_libraries` to identify weak points
3. Drill into specifics with `check_library_security` for flagged libraries
4. Check `check_chgsyslibl_security` — can *PUBLIC modify the system library list?
5. Cross-reference with `analyze_library_list_security` for the full picture
6. If vulnerable libraries found, check `list_system_libraries_allowing_table_creation`
   to see if *PUBLIC can create objects in system libraries

**What to watch for:**
- *PUBLIC with *ADD or *CHANGE on system libraries = CWE-426 (search path attack)
- *ADD on QSYS itself is the highest-severity case
- CHGSYSLIBL not *EXCLUDE for *PUBLIC means any user can alter the system library list
- User library list entries (QUSRLIBL) are also exploitable
- NAMING(*SYS) + *LIBL resolution is the exploitable path

## 2. User Profile & Impersonation

**Toolset:** `security_all`

**Tools:**
- `list_user_profiles_vulnerable_to_impersonation` — profiles where *PUBLIC
  authority is not *EXCLUDE, making them targets for profile swap attacks
  (QSYGETPH/QWTSETP APIs)
- `list_users_who_can_see_all_db2_data` — profiles with *ALLOBJ or *SAVSYS
  special authorities (can read any Db2 data on the system)
- `generate_impersonation_lockdown_commands` — generates GRTOBJAUT CL commands
  to set *PUBLIC to *EXCLUDE on vulnerable profiles (read-only — produces
  commands for the admin to review, does NOT execute them)
- `execute_impersonation_lockdown` — WRITE operation: executes the lockdown
  commands (requires confirmation, destructive)

**Investigation procedure:**
1. `list_user_profiles_vulnerable_to_impersonation` to find exposure
2. Cross-reference with `list_users_who_can_see_all_db2_data` to identify
   profiles that are both impersonatable AND have broad data access
3. Use `introspect_security` category='authority' to see special authority distribution
4. If the admin asks for lockdown steps: `generate_impersonation_lockdown_commands`
5. If the admin approves execution: `execute_impersonation_lockdown` (confirm first)

**Exploitation vector:**
An attacker can submit a job running under a vulnerable profile:
`SBMJOB CMD(CHGUSRPRF USRPRF(JOEUSER) SPCAUT(*ALLOBJ *SECADM)) USER(TOPADMIN)`
— if TOPADMIN has *PUBLIC *USE, this grants the attacker *ALLOBJ and *SECADM.

**IBM i 7.6 protection:**
`CHGFCNUSG FCNID(QIBM_RUN_UNDER_USER_NO_AUTH) USER(profile) USAGE(*DENIED)`
prevents anyone from swapping to the protected profile's identity. Recommend this
for all high-privilege profiles on IBM i 7.5+ and 7.6.

**What to watch for:**
- A profile that is impersonatable AND has *ALLOBJ = critical risk
- Even disabled profiles with *USE *PUBLIC are exploitable if the password is set
- Group profile membership can compound the risk
- Service accounts should have PASSWORD(*NOPWD) or *PUBLIC *EXCLUDE
- Profiles excluded from lockdown by default: QDBSHR, QDBSHRDO, QDOC, QTMPLPD

## 3. Limited Capabilities Bypass

**Toolset:** `security_all`

**Tools:**
- `users_with_limited_capabilities` — users with LMTCPB(*YES)
- `commands_allowed_for_users_with_limited_capabilities` — commands they can still execute

**Investigation procedure:**
1. Find limited-capability users via `users_with_limited_capabilities`
2. Check which commands they can still run via
   `commands_allowed_for_users_with_limited_capabilities`
3. Cross-reference: if attack vector commands (ADDPFTRG, CRTPGM, CRTSRVPGM,
   SAVOBJ, SAVLIB, CRTDUPOBJ, CPYF) are in the allowed list, the limited
   capability setting is ineffective for security
4. Check if limited-cap users also have special authorities via
   `introspect_security(category='authority')`
5. Assess: limited capabilities restricts the command line but NOT SQL or API access

**What to watch for:**
- Limited capabilities provides a false sense of security — it only restricts
  the CL command line, not SQL-based interfaces
- If dangerous commands have allow_limited_user='YES', the control is bypassed
- Always check SQL and API access paths separately from command-line restrictions

## 4. Public Authority on Database Files

**Toolset:** `security_all`

**Detection tools:**
- `list_db_files_readable_by_any_user` — *PUBLIC read access exposure
- `list_db_files_writable_by_any_user` — *PUBLIC insert access exposure
- `list_db_files_deletable_by_any_user` — *PUBLIC delete access exposure
- `list_db_files_updatable_by_any_user` — *PUBLIC update access exposure

**Investigation procedure:**
1. Start with the most dangerous: writable files (`list_db_files_writable_by_any_user`)
2. Check deletable files (`list_db_files_deletable_by_any_user`)
3. Check updatable files (`list_db_files_updatable_by_any_user`)
4. Check readable files (`list_db_files_readable_by_any_user`) — lower severity
   but data exposure risk
5. Group findings by library to identify concentrated risk areas
6. Cross-reference writable/updatable files with trigger attack exposure —
   a file that is both updatable AND trigger-exposed is a compound risk

**Authority requirements (IBM i authority chain):**
- Read: *USE on library + *OBJOPR + *READ on file
- Insert: *USE on library + *OBJOPR + *ADD on file
- Delete: *USE on library + *OBJOPR + *DLT on file
- Update: *USE on library + *OBJOPR + *UPD on file

**What to watch for:**
- Write/Delete/Update on *PUBLIC = HIGH severity
- Read on *PUBLIC for sensitive data (payroll, auth, config) = MEDIUM-HIGH
- Files exposed to both update AND trigger attack = CRITICAL (trigger chain)
