# Attack Vector Gotchas

Consolidated gotchas for all 10 attack vectors. These are the most common
sources of false positives, missed findings, and incorrect severity ratings.

## trigger_attack
- Disabled user profiles with triggers still pose a risk if the profile owns files
- QTEMP triggers are not persistent but can be recreated per-job
- Check both *OBJALTER and *ALL authority — both allow trigger creation

## rename_attack
- This affects *FILE, *PGM, *SRVPGM, and *CMD object types
- Objects in QSYS are especially high-risk due to universal search path resolution
- *OBJMGT alone (without *OBJOPR) is still sufficient for RNMOBJ

## library_list_attack
- CHGSYSLIBL command authority is a separate but related risk
- User library list entries are also exploitable
- *ADD on QSYS itself is the highest-severity case

## adopted_authority
- USRPRF(*OWNER) is the default for ILE programs — many adopt unknowingly
- The risk compounds with trigger attacks
- Service programs (*SRVPGM) also adopt authority

## impersonation
- Even disabled profiles with *USE *PUBLIC are exploitable if the password is set
- Group profile membership can compound the risk
- Special authorities (*ALLOBJ, *SECADM) make this critical severity

## public_read
- Files in QSYS2 and QSYS are system files — exclude from findings
- Severity depends on data classification (PII = HIGH, config = LOW)
- *PUBLIC *CHANGE includes read — check for that too

## public_write
- Journal files may record the insertion but the damage is already done
- Trigger programs on writable files compound the risk
- *PUBLIC *CHANGE includes *ADD — check for that too

## public_delete
- *PUBLIC *ALL includes delete — common in legacy environments
- CLRPFM (clear physical file member) is even more destructive
- Dependent logical files may prevent some deletes but not all

## public_update
- *PUBLIC *CHANGE includes update authority
- Financial and audit trail files are highest priority for remediation
- Before/after images in journals are critical for detecting tampering

## command_authority
- ADDPFTRG with *PUBLIC *USE is the #1 enabler of trigger attacks
- SAVOBJ/SAVLIB enable data exfiltration even without direct file access
- CRTDUPOBJ can copy restricted objects to accessible libraries
