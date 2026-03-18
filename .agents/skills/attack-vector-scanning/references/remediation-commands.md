# Remediation Commands

GRTOBJAUT, CHGPGM, and related CL commands for remediating each attack vector.

## trigger_attack
```
GRTOBJAUT OBJ(library/file) OBJTYPE(*FILE) USER(*PUBLIC) AUT(*EXCLUDE)
RMVPFTRG  — remove unauthorized triggers
```
Review QAUDCTL/QAUDLVL for trigger auditing.

## rename_attack
```
GRTOBJAUT OBJ(library/object) OBJTYPE(*FILE) USER(*PUBLIC) AUT(*USE)
```
Remove *OBJMGT from *PUBLIC for sensitive objects.
Enable object auditing via CHGOBJAUD.

## library_list_attack
```
GRTOBJAUT OBJ(library) OBJTYPE(*LIB) USER(*PUBLIC) AUT(*USE)
GRTOBJAUT OBJ(CHGSYSLIBL) OBJTYPE(*CMD) USER(*PUBLIC) AUT(*EXCLUDE)
```
Review library list order to minimize attack surface.

## adopted_authority
```
CHGPGM PGM(library/program) USRPRF(*USER)
GRTOBJAUT OBJ(library/program) OBJTYPE(*PGM) USER(*PUBLIC) AUT(*EXCLUDE)
```
Use authorization lists for controlled access.

## impersonation
```
CHGUSRPRF USRPRF(profile) PASSWORD(*NOPWD)
GRTOBJAUT OBJ(profile) OBJTYPE(*USRPRF) USER(*PUBLIC) AUT(*EXCLUDE)
```
Use `generate_impersonation_lockdown_commands` for automated remediation.

## public_read / public_write / public_delete / public_update
```
GRTOBJAUT OBJ(library/file) OBJTYPE(*FILE) USER(*PUBLIC) AUT(*EXCLUDE)
```
Use authorization lists for group-based access.
Implement row/column access control (RCAC) for fine-grained security.
Enable journaling with IMAGES(*BOTH) for tamper detection.

## command_authority
```
GRTOBJAUT OBJ(ADDPFTRG) OBJTYPE(*CMD) USER(*PUBLIC) AUT(*EXCLUDE)
GRTOBJAUT OBJ(CRTPGM) OBJTYPE(*CMD) USER(*PUBLIC) AUT(*EXCLUDE)
GRTOBJAUT OBJ(CRTSRVPGM) OBJTYPE(*CMD) USER(*PUBLIC) AUT(*EXCLUDE)
GRTOBJAUT OBJ(SAVOBJ) OBJTYPE(*CMD) USER(*PUBLIC) AUT(*EXCLUDE)
GRTOBJAUT OBJ(SAVLIB) OBJTYPE(*CMD) USER(*PUBLIC) AUT(*EXCLUDE)
GRTOBJAUT OBJ(CRTDUPOBJ) OBJTYPE(*CMD) USER(*PUBLIC) AUT(*EXCLUDE)
GRTOBJAUT OBJ(CPYF) OBJTYPE(*CMD) USER(*PUBLIC) AUT(*EXCLUDE)
```
Create an authorization list for developers who need these commands.
