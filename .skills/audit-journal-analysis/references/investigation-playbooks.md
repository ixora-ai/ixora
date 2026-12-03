# Investigation playbooks

Starting points for incidents that span entry types. Adapt the order,
windows and filters to the question; run only the queries that add
evidence. Replace `ADMIN`, `ACMEDEV` and the windows with the case's values.

Contents: Impersonation · Privilege escalation · Configuration drift

## Impersonation

Question: did someone act as a profile without signing on as it?

1. Who obtained a handle, token or swap to the profile, from where:

   ```sql
   SELECT user_name, entry_type_detail, remote_address, COUNT(*) AS n,
          MIN(entry_timestamp) AS first_seen, MAX(entry_timestamp) AS last_seen
     FROM TABLE (SYSTOOLS.AUDIT_JOURNAL_PS(
            STARTING_TIMESTAMP => CURRENT TIMESTAMP - 6 HOURS))
     WHERE user_profile_name = 'ADMIN'
       AND user_name <> 'ADMIN'
     GROUP BY user_name, entry_type_detail, remote_address
     ORDER BY n DESC
   ```

   Host servers running as QUSER are expected swappers; anything else needs
   an explanation.
2. Failed attempts leading up to it: PW (grouped by `AUDIT_USER_NAME` and
   `REMOTE_ADDRESS`) and AF for the swapping user.
3. What the job did afterwards: CD entries for its `QUALIFIED_JOB_NAME`,
   when the user has command auditing.
4. What the profile can do now: `STATUS`, `SPECIAL_AUTHORITIES` and
   `GROUP_PROFILE_NAME` in `QSYS2.USER_INFO_BASIC`.

## Privilege escalation

Question: did a user gain authority they should not have?

- Special authorities granted or changed:

  ```sql
  SELECT entry_timestamp, user_name, user_profile, command_type,
         previous_special_authorities, special_authorities
    FROM TABLE (SYSTOOLS.AUDIT_JOURNAL_CP(
           STARTING_TIMESTAMP => CURRENT TIMESTAMP - 30 DAYS))
    WHERE special_authorities IS DISTINCT FROM previous_special_authorities
    ORDER BY entry_timestamp DESC
  ```

- *PUBLIC given the authority that enables trigger and rename attacks:

  ```sql
  SELECT entry_timestamp, user_name, object_library, object_name,
         command_type, object_alter, object_management
    FROM TABLE (SYSTOOLS.AUDIT_JOURNAL_CA(
           STARTING_TIMESTAMP => CURRENT TIMESTAMP - 7 DAYS))
    WHERE user_profile_name = '*PUBLIC'
      AND object_type = '*FILE'
      AND (object_alter = 'YES' OR object_management = 'YES')
      AND command_type IN ('GRANT', 'REPLACE')
  ```

- New programs in application libraries (possible trigger programs): CO
  with `OBJECT_LIBRARY = 'ACMEDEV'` and `OBJECT_TYPE IN ('*PGM', '*SRVPGM')`.
  `QSYS2.SYSTRIGGERS.CREATED` dates the trigger itself.
- Commands that deploy or grant: CD with
  `OBJECT_NAME IN ('ADDPFTRG', 'CHGUSRPRF', 'GRTOBJAUT', 'SBMJOB')`.
- Which adopted-authority programs ran, and for whom (needs *PGMADP):

  ```sql
  SELECT object_library, object_name, object_owner, user_name, COUNT(*) AS uses
    FROM TABLE (SYSTOOLS.AUDIT_JOURNAL_AP(
           STARTING_TIMESTAMP => CURRENT TIMESTAMP - 1 DAY))
    GROUP BY object_library, object_name, object_owner, user_name
    ORDER BY uses DESC
  ```

## Configuration drift

Question: what security configuration changed, and who changed it?

- SV for security system values (the SKILL.md example), filtered to
  QSECURITY, QAUD*, QCRTAUT, QPWD*, QMAXSIGN, QALWOBJRST and QUSEADPAUT.
- CP for profile changes (the query above), CA for authority changes on
  objects that matter (`OBJECT_LIBRARY IN ('QSYS', 'ACMEDEV')`).
- Current values from `SELECT * FROM qsys2.security_info`, rated against
  the system-audit skill's baseline.
- A drop in QAUDLVL or QAUDCTL is itself an incident: it hides everything
  after it.
