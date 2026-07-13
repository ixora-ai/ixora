# Investigation Playbooks

Step-by-step investigation procedures for common security scenarios.
Each playbook cross-references multiple audit journal entry types.

## Impersonation Investigation

1. Query `AUDIT_JOURNAL_PS` for profile swap events in the time window
2. Cross-reference with `AUDIT_JOURNAL_AF` for failed attempts before success
   (may indicate brute force before successful swap)
3. Check `AUDIT_JOURNAL_CD` for commands executed after the swap
   (especially CHGUSRPRF, GRTOBJAUT, SAVOBJ)
4. Verify the swapped-to profile via `QSYS2.USER_INFO` — check special
   authorities, status, and group memberships

## Privilege Escalation Investigation

1. Query `AUDIT_JOURNAL_AP` for adopted authority usage in the time window
2. Cross-reference with `AUDIT_JOURNAL_CO` for trigger creation on those files
   (indicates trigger-based escalation)
3. Check `AUDIT_JOURNAL_CA` for recent authority grants that enabled the path
   (GRTOBJAUT adding *OBJALTER, *ALL, etc.)
4. Review `AUDIT_JOURNAL_CD` for ADDPFTRG command execution
   (direct trigger deployment)

## Configuration Drift Detection

1. Query `AUDIT_JOURNAL_SV` for system value changes
   (focus on QSECURITY, QAUDCTL, QAUDLVL, QCRTAUT, QPWDLVL)
2. Check `AUDIT_JOURNAL_CP` for user profile modifications
   (special authority grants, status changes)
3. Review `AUDIT_JOURNAL_CA` for authority changes
   (GRTOBJAUT/RVKOBJAUT on critical objects)
4. Compare current values against baseline via `QSYS2.SYSTEM_VALUE_INFO`
   (use `system-audit` skill's baseline-thresholds.md for recommended values)
