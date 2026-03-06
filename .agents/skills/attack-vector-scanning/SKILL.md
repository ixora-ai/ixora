---
name: attack-vector-scanning
description: >
  Reference for the 10 IBM i security attack vectors. Maps each vector to its
  MCP scanning tool, authority chain, common gotchas, and remediation commands.
  Use when scanning for vulnerabilities, investigating a specific attack vector,
  or verifying that all 10 vectors were covered in an assessment.
---

# Attack Vector Scanning

There are 10 known attack vectors on IBM i. Each maps to a dedicated MCP tool.
A complete security assessment must scan all 10 — partial scans miss attack chains.

## Quick Reference

| # | Vector ID | MCP Tool | Default Severity |
|---|-----------|----------|-----------------|
| 1 | trigger_attack | `list_db_files_exposed_to_trigger_attack` | CRITICAL |
| 2 | rename_attack | `list_files_exposed_to_rename_attack` | CRITICAL |
| 3 | library_list_attack | `list_system_libraries_allowing_table_creation` | CRITICAL |
| 4 | adopted_authority | `list_adopted_authority_programs_with_public_access` | HIGH |
| 5 | impersonation | `list_user_profiles_vulnerable_to_impersonation` | HIGH |
| 6 | public_read | `list_db_files_readable_by_any_user` | MEDIUM |
| 7 | public_write | `list_db_files_writable_by_any_user` | HIGH |
| 8 | public_delete | `list_db_files_deletable_by_any_user` | HIGH |
| 9 | public_update | `list_db_files_updatable_by_any_user` | HIGH |
| 10 | command_authority | `list_public_authority_on_attack_vector_commands` | HIGH |

## Scanning Workflow

1. Call `introspect_security` with category="all" for baseline context
2. For each vector, call the corresponding MCP tool
3. Record raw results (counts, object names, authority levels)
4. Call `save_finding` for each significant result
5. Present structured data report organized by vector

## Vector Details

### 1. Trigger-Based Attack (trigger_attack)

**CWE:** CWE-284 | **Default Severity:** CRITICAL

Programs that adopt authority can be exploited via triggers. An attacker creates
a trigger on a file used by an adopted-authority program, causing the trigger
program to run under elevated authority.

**Authority Chain:**
1. *PUBLIC has *OBJALTER or *ALL on a file used by an adopted-authority program
2. Attacker adds trigger to that file
3. Trigger program executes under the adopted authority context
4. Attacker gains elevated privileges

**Gotchas:**
- Disabled user profiles with triggers still pose a risk if the profile owns files
- QTEMP triggers are not persistent but can be recreated per-job
- Check both *OBJALTER and *ALL authority — both allow trigger creation

**Remediation:**
- `GRTOBJAUT OBJ(library/file) OBJTYPE(*FILE) USER(*PUBLIC) AUT(*EXCLUDE)`
- `RMVPFTRG` to remove unauthorized triggers
- Review QAUDCTL/QAUDLVL for trigger auditing

---

### 2. Rename Attack (rename_attack)

**CWE:** CWE-284 | **Default Severity:** CRITICAL

An attacker renames a legitimate object and replaces it with a malicious one.
Programs referencing the object by name use the attacker's replacement instead.

**Authority Chain:**
1. *PUBLIC has *OBJMGT or *ALL on an object in a search path library
2. Attacker renames the legitimate object
3. Attacker creates a replacement with the original name
4. Programs referencing the name now execute the malicious replacement

**Gotchas:**
- This affects *FILE, *PGM, *SRVPGM, and *CMD object types
- Objects in QSYS are especially high-risk due to universal search path resolution
- *OBJMGT alone (without *OBJOPR) is still sufficient for RNMOBJ

**Remediation:**
- `GRTOBJAUT OBJ(library/object) OBJTYPE(*FILE) USER(*PUBLIC) AUT(*USE)`
- Remove *OBJMGT from *PUBLIC for sensitive objects
- Enable object auditing via CHGOBJAUD

---

### 3. Library List Attack (library_list_attack)

**CWE:** CWE-426 | **Default Severity:** CRITICAL

If *PUBLIC can create objects in a system library that appears early in the
library list, an attacker can place a malicious object with the same name as a
legitimate one. The system resolves the name to the attacker's version first.

**Authority Chain:**
1. *PUBLIC has *ADD authority on a library in the system library list
2. Attacker creates object with same name as a legitimate program
3. Library list resolution finds the attacker's object first
4. Users unknowingly execute the malicious version

**Gotchas:**
- CHGSYSLIBL command authority is a separate but related risk
- User library list entries are also exploitable
- *ADD on QSYS itself is the highest-severity case

**Remediation:**
- `GRTOBJAUT OBJ(library) OBJTYPE(*LIB) USER(*PUBLIC) AUT(*USE)`
- `GRTOBJAUT OBJ(CHGSYSLIBL) OBJTYPE(*CMD) USER(*PUBLIC) AUT(*EXCLUDE)`
- Review library list order to minimize attack surface

---

### 4. Adopted Authority Escalation (adopted_authority)

**CWE:** CWE-269 | **Default Severity:** HIGH

Programs compiled with USRPRF(*OWNER) adopt the authority of the program owner
during execution. If such programs have *PUBLIC *USE or greater, any user can
execute them and temporarily gain the owner's authority — potentially *ALLOBJ.

**Authority Chain:**
1. Program compiled with USRPRF(*OWNER) owned by a powerful profile
2. *PUBLIC has *USE or greater on the program
3. Any authenticated user can run the program
4. While running, the user has the owner's authority

**Gotchas:**
- USRPRF(*OWNER) is the default for ILE programs — many adopt unknowingly
- The risk compounds with trigger attacks
- Service programs (*SRVPGM) also adopt authority

**Remediation:**
- `CHGPGM PGM(library/program) USRPRF(*USER)` where possible
- `GRTOBJAUT OBJ(library/program) OBJTYPE(*PGM) USER(*PUBLIC) AUT(*EXCLUDE)`
- Use authorization lists for controlled access

---

### 5. User Profile Impersonation (impersonation)

**CWE:** CWE-287 | **Default Severity:** HIGH

Profiles where *PUBLIC has *USE authority and the password is not *NOPWD can be
targets for swap-profile attacks via QSYGETPH/QWTSETP APIs.

**Authority Chain:**
1. *PUBLIC has *USE on a user profile
2. Profile has a usable password (not *NOPWD)
3. Attacker uses QSYGETPH/QWTSETP APIs to swap profiles
4. Attacker operates under the impersonated identity

**Gotchas:**
- Even disabled profiles with *USE *PUBLIC are exploitable if the password is set
- Group profile membership can compound the risk
- Special authorities (*ALLOBJ, *SECADM) make this critical severity

**Remediation:**
- `CHGUSRPRF USRPRF(profile) PASSWORD(*NOPWD)` for service accounts
- `GRTOBJAUT OBJ(profile) OBJTYPE(*USRPRF) USER(*PUBLIC) AUT(*EXCLUDE)`
- `generate_impersonation_lockdown_commands` for automated remediation

---

### 6. Unrestricted Public Read (public_read)

**CWE:** CWE-200 | **Default Severity:** MEDIUM

Database files where *PUBLIC has read authority (*OBJOPR + *READ) can be accessed
by any authenticated user on the system.

**Gotchas:**
- Files in QSYS2 and QSYS are system files — exclude from findings
- Severity depends on data classification (PII = HIGH, config = LOW)
- *PUBLIC *CHANGE includes read — check for that too

**Remediation:**
- `GRTOBJAUT OBJ(library/file) OBJTYPE(*FILE) USER(*PUBLIC) AUT(*EXCLUDE)`
- Use authorization lists for group-based access
- Implement row/column access control (RCAC) for fine-grained security

---

### 7. Unrestricted Public Write (public_write)

**CWE:** CWE-284 | **Default Severity:** HIGH

Database files where *PUBLIC has write authority (*OBJOPR + *ADD) allow any
authenticated user to insert records.

**Gotchas:**
- Journal files may record the insertion but the damage is already done
- Trigger programs on writable files compound the risk
- *PUBLIC *CHANGE includes *ADD — check for that too

**Remediation:**
- `GRTOBJAUT OBJ(library/file) OBJTYPE(*FILE) USER(*PUBLIC) AUT(*EXCLUDE)`
- Review application requirements for write access
- Implement journaling for audit trail

---

### 8. Unrestricted Public Delete (public_delete)

**CWE:** CWE-284 | **Default Severity:** HIGH

Database files where *PUBLIC has delete authority (*OBJOPR + *DLT) allow any
authenticated user to remove records.

**Gotchas:**
- *PUBLIC *ALL includes delete — common in legacy environments
- CLRPFM (clear physical file member) is even more destructive
- Dependent logical files may prevent some deletes but not all

**Remediation:**
- `GRTOBJAUT OBJ(library/file) OBJTYPE(*FILE) USER(*PUBLIC) AUT(*EXCLUDE)`
- Implement journaling with IMAGES(*BOTH) for recovery
- Review application-level delete controls

---

### 9. Unrestricted Public Update (public_update)

**CWE:** CWE-284 | **Default Severity:** HIGH

Database files where *PUBLIC has update authority (*OBJOPR + *UPD) allow any
authenticated user to modify existing records.

**Gotchas:**
- *PUBLIC *CHANGE includes update authority
- Financial and audit trail files are highest priority for remediation
- Before/after images in journals are critical for detecting tampering

**Remediation:**
- `GRTOBJAUT OBJ(library/file) OBJTYPE(*FILE) USER(*PUBLIC) AUT(*EXCLUDE)`
- Implement row/column access control (RCAC)
- Enable journaling with IMAGES(*BOTH) for tamper detection

---

### 10. Dangerous Command Public Authority (command_authority)

**CWE:** CWE-284 | **Default Severity:** HIGH

Security-sensitive commands (ADDPFTRG, CRTPGM, CRTSRVPGM, SAVOBJ, SAVLIB,
CRTDUPOBJ, CPYF) with excessive *PUBLIC authority enable unauthorized system
modifications.

**Gotchas:**
- ADDPFTRG with *PUBLIC *USE is the #1 enabler of trigger attacks
- SAVOBJ/SAVLIB enable data exfiltration even without direct file access
- CRTDUPOBJ can copy restricted objects to accessible libraries

**Remediation:**
- `GRTOBJAUT OBJ(ADDPFTRG) OBJTYPE(*CMD) USER(*PUBLIC) AUT(*EXCLUDE)`
- `GRTOBJAUT OBJ(CRTPGM) OBJTYPE(*CMD) USER(*PUBLIC) AUT(*EXCLUDE)`
- Create an authorization list for developers who need these commands
