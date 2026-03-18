# Attack Vector Details

Detailed description and authority chain for each of the 10 IBM i attack vectors.
For gotchas per vector, see `gotchas.md`. For remediation commands, see `remediation-commands.md`.

## 1. Trigger-Based Attack (trigger_attack)

**CWE:** CWE-284 | **Default Severity:** CRITICAL

Programs that adopt authority can be exploited via triggers. An attacker creates
a trigger on a file used by an adopted-authority program, causing the trigger
program to run under elevated authority.

**Authority Chain:**
1. *PUBLIC has *OBJALTER or *ALL on a file used by an adopted-authority program
2. Attacker adds trigger to that file
3. Trigger program executes under the adopted authority context
4. Attacker gains elevated privileges

## 2. Rename Attack (rename_attack)

**CWE:** CWE-284 | **Default Severity:** CRITICAL

An attacker renames a legitimate object and replaces it with a malicious one.
Programs referencing the object by name use the attacker's replacement instead.

**Authority Chain:**
1. *PUBLIC has *OBJMGT or *ALL on an object in a search path library
2. Attacker renames the legitimate object
3. Attacker creates a replacement with the original name
4. Programs referencing the name now execute the malicious replacement

## 3. Library List Attack (library_list_attack)

**CWE:** CWE-426 | **Default Severity:** CRITICAL

If *PUBLIC can create objects in a system library that appears early in the
library list, an attacker can place a malicious object with the same name as a
legitimate one. The system resolves the name to the attacker's version first.

**Authority Chain:**
1. *PUBLIC has *ADD authority on a library in the system library list
2. Attacker creates object with same name as a legitimate program
3. Library list resolution finds the attacker's object first
4. Users unknowingly execute the malicious version

## 4. Adopted Authority Escalation (adopted_authority)

**CWE:** CWE-269 | **Default Severity:** HIGH

Programs compiled with USRPRF(*OWNER) adopt the authority of the program owner
during execution. If such programs have *PUBLIC *USE or greater, any user can
execute them and temporarily gain the owner's authority — potentially *ALLOBJ.

**Authority Chain:**
1. Program compiled with USRPRF(*OWNER) owned by a powerful profile
2. *PUBLIC has *USE or greater on the program
3. Any authenticated user can run the program
4. While running, the user has the owner's authority

## 5. User Profile Impersonation (impersonation)

**CWE:** CWE-287 | **Default Severity:** HIGH

Profiles where *PUBLIC has *USE authority and the password is not *NOPWD can be
targets for swap-profile attacks via QSYGETPH/QWTSETP APIs.

**Authority Chain:**
1. *PUBLIC has *USE on a user profile
2. Profile has a usable password (not *NOPWD)
3. Attacker uses QSYGETPH/QWTSETP APIs to swap profiles
4. Attacker operates under the impersonated identity

## 6. Unrestricted Public Read (public_read)

**CWE:** CWE-200 | **Default Severity:** MEDIUM

Database files where *PUBLIC has read authority (*OBJOPR + *READ) can be accessed
by any authenticated user on the system.

## 7. Unrestricted Public Write (public_write)

**CWE:** CWE-284 | **Default Severity:** HIGH

Database files where *PUBLIC has write authority (*OBJOPR + *ADD) allow any
authenticated user to insert records.

## 8. Unrestricted Public Delete (public_delete)

**CWE:** CWE-284 | **Default Severity:** HIGH

Database files where *PUBLIC has delete authority (*OBJOPR + *DLT) allow any
authenticated user to remove records.

## 9. Unrestricted Public Update (public_update)

**CWE:** CWE-284 | **Default Severity:** HIGH

Database files where *PUBLIC has update authority (*OBJOPR + *UPD) allow any
authenticated user to modify existing records.

## 10. Dangerous Command Public Authority (command_authority)

**CWE:** CWE-284 | **Default Severity:** HIGH

Security-sensitive commands (ADDPFTRG, CRTPGM, CRTSRVPGM, SAVOBJ, SAVLIB,
CRTDUPOBJ, CPYF) with excessive *PUBLIC authority enable unauthorized system
modifications.
