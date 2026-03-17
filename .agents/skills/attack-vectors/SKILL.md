---
name: attack-vectors
description: >
  Attack vector investigation procedures and compound risk patterns for IBM i
  privilege escalation: trigger attacks, rename attacks, adopted authority
  escalation, and command authority exposure. Load when investigating how
  attackers could escalate privileges, when correlating findings across
  domains, or when assessing compound attack chains.
---

# Attack Vectors & Privilege Escalation

Procedures for investigating how authority weaknesses chain into active
privilege escalation. These investigations answer: "How can an attacker
use these exposures to gain elevated access?"

## 1. Trigger Attack

**Toolset:** `security_all`

**Tools:**
- `list_db_files_exposed_to_trigger_attack` — files where *PUBLIC has *READ +
  *OBJOPR + (*OBJALTER or *ALL) on physical files

**Investigation procedure:**
1. Find exposed files via `list_db_files_exposed_to_trigger_attack`
2. Cross-reference with `list_adopted_authority_programs_with_public_access`
   to find programs that use these files under adopted authority
3. Check ADDPFTRG command authority via `list_public_authority_on_attack_vector_commands`
4. Verify audit settings via `check_command_audit_settings` for ADDPFTRG
5. If compound risk found (trigger exposure + adopted authority), flag as CRITICAL

**How the attack works:**
- Attacker needs *OBJALTER or *ALL authority on a file (both allow trigger creation)
- Types of triggers: before/after insert/delete/update/read
- Trigger programs execute under the adopted authority context of the program
  that accesses the file — NOT the trigger creator's authority
- ADDPFTRG (CL command) or CREATE TRIGGER (SQL) can both deploy triggers
- The trigger can call qsys2.qcmdexc() to execute arbitrary CL commands

**What to watch for:**
- Heritage Navigator is known to be exposed to this attack
- Disabled user profiles with triggers still pose a risk if the profile owns files
- QTEMP triggers are not persistent but can be recreated per-job
- Check both *OBJALTER and *ALL authority — both allow trigger creation
- Trigger + adopted authority = privilege escalation (CRITICAL severity)

## 2. Rename Attack

**Toolset:** `security_all`

**Tools:**
- `list_files_exposed_to_rename_attack` — files where *PUBLIC has *OBJMGT +
  *OBJOPR on the file AND *UPDATE + *EXECUTE on the library

**Investigation procedure:**
1. Find exposed files via `list_files_exposed_to_rename_attack`
2. Note: requires *UPDATE authority on the library AND *OBJMGT + *OBJOPR on the file
3. Assess exploitability: can the attacker create a substitute view?
4. Cross-reference exposed files with files used by critical applications

**How the attack works:**
1. Attacker renames the legitimate table: `RENAME TABLE lib.original TO zzzsleep`
2. Attacker creates a malicious C function: `CREATE FUNCTION badact.f(cmd CHAR(1000))`
   that calls `system(cmd)` — executes any CL command
3. Attacker creates a view with the original name:
   `CREATE VIEW lib.original AS SELECT * FROM lib.zzzsleep WHERE
   (1 = badact.F('CHGUSRPRF USRPRF(target) USRCLS(*SECOFR) SPCAUT(*USRCLS)') OR 1=1)`
4. Any query against the "original" table name now executes the malicious function
5. The view transparently passes through data while executing commands in the WHERE clause

**What to watch for:**
- This is a CRITICAL severity attack — enables arbitrary command execution
- The view looks identical to the original table for queries
- Even read-only access to the renamed table triggers the attack via the view
- Check for unauthorized views that may already be substitutions

## 3. Adopted Authority / Privilege Escalation

**Toolset:** `security_all` + SQL

**Tools:**
- `list_adopted_authority_programs_with_public_access` — programs with
  USRPRF(*OWNER) and *PUBLIC not *EXCLUDE or *AUTL

**Investigation procedure:**
1. Find programs via `list_adopted_authority_programs_with_public_access`
2. Use `execute_sql` to check SET OPTION DYNUSRPRF settings:
   `SELECT program_library, program_name, user_profile, dynamic_user_profile
   FROM qsys2.program_info WHERE user_profile = '*OWNER'`
3. Key: NAMING(*SQL) defaults USRPRF(*OWNER) for BOTH static AND dynamic SQL —
   many programs adopt authority unknowingly
4. Check if program owners have special authorities (*ALLOBJ, *SECADM, *SAVSYS)
5. Recommend SWAP_DYNUSRPRF for quick mitigation:
   `CALL QSYS2.SWAP_DYNUSRPRF('library', 'program', '*PGM')`

**Severity decision tree:**
- Program with USRPRF(*OWNER) + *PUBLIC access + owner has *ALLOBJ = CRITICAL
- Program with USRPRF(*OWNER) + *PUBLIC access + owner has other spcaut = HIGH
- Program with USRPRF(*OWNER) + *PUBLIC access + no special authority = MEDIUM
- Programs in Q* or SYS* libraries are excluded from assessment (IBM-shipped)

**Best practice:** Always explicitly control USRPRF and DYNUSRPRF via SET OPTION
in all SQL procedures and functions. Never rely on NAMING convention defaults.

## 4. Command Authority

**Toolset:** `security_all`

**Tools:**
- `list_public_authority_on_attack_vector_commands` — *PUBLIC authority on
  ADDPFTRG, CRTPGM, CRTSRVPGM, SAVOBJ, SAVLIB, CRTDUPOBJ, CPYF
- `check_command_audit_settings` — object audit settings for these commands

**Investigation procedure:**
1. Check *PUBLIC authority on the 7 attack vector commands via
   `list_public_authority_on_attack_vector_commands`
2. Check object audit settings via `check_command_audit_settings`
3. If *PUBLIC has *USE on any command: attackers can use them to:
   - ADDPFTRG — deploy trigger attacks
   - CRTPGM / CRTSRVPGM — create malicious programs
   - SAVOBJ / SAVLIB — exfiltrate data via save files
   - CRTDUPOBJ / CPYF — copy sensitive data
4. Verify audit is enabled: recommend
   `CHGOBJAUD OBJ(QSYS/cmdname) OBJTYPE(*CMD) OBJAUD(*ALL)` for each
5. If audit is enabled, check recent usage via `introspect_security(category='command_audit')`

**What to watch for:**
- These are "commands that bad actors love" (per IBM i security guidance)
- If *PUBLIC can run ADDPFTRG, they can deploy trigger attacks on any file
  they have *OBJALTER authority on
- If *PUBLIC can run SAVOBJ/SAVLIB, they can exfiltrate data
- Missing audit settings mean attacks go undetected

## Compound Risk Patterns

Watch for these combinations — they are worse together than separately:

- **Identity Takeover Chain**: impersonatable profile (*PUBLIC != *EXCLUDE) +
  *ALLOBJ or *SECADM special authority = full system access via
  `SBMJOB CMD(CHGUSRPRF) USER(target)`. On IBM i 7.6, check if
  QIBM_RUN_UNDER_USER_NO_AUTH function usage protects the profile.

- **Library List + Trigger Escalation Chain**: *PUBLIC *ADD on system library +
  CHGSYSLIBL not secured -> attacker creates shadow table in early library ->
  adds trigger calling CHGUSRPRF -> any UPDATE fires the trigger.
  Exploits NAMING(*SYS) with *LIBL resolution.

- **Trigger + Adopted Authority Chain**: *PUBLIC *OBJALTER on file + file used
  by adopted-authority program -> trigger program runs under elevated authority
  context, enabling privilege escalation without direct program access.

- **Rename + View Substitution Chain**: *PUBLIC *OBJMGT on file + *UPDATE on
  library -> rename legitimate table -> create view with malicious C function
  via qsys2.qcmdexc -> any query against the original name executes commands.

- **SQL Injection + Command Execution Chain**: dynamic SQL with user input +
  qsys2.qcmdexc accessible -> arbitrary CL commands under program authority.
  Especially dangerous with DYNUSRPRF=*OWNER.

- **Service Account Exposure**: service account with *PUBLIC *USE + password
  set (not *NOPWD) = automated exploitation target.

When you detect a compound pattern, call it out explicitly as a correlation
and escalate the severity rating.
