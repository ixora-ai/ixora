---
name: identity-investigation
description: >
  Procedures for investigating IBM i user profile and identity risks. Load when:
  (1) assessing impersonation-vulnerable profiles, (2) finding default passwords
  or inactive privileged accounts, (3) analyzing group profile inheritance and
  service account hygiene.
---

# Identity Investigation

Procedures for assessing user profile security: impersonation risks,
excessive privileges, password hygiene, inactive accounts, and group
profile inheritance chains.

## Quick Dispatch

| Check | Method | Key Table |
|-------|--------|-----------|
| Impersonation risk | `list_user_profiles_vulnerable_to_impersonation` | QSYS2.USER_INFO |
| Broad data access | `list_users_who_can_see_all_db2_data` | QSYS2.USER_INFO |
| Limited capability bypass | `users_with_limited_capabilities` | QSYS2.USER_INFO |
| Special authority summary | `introspect_security("authority")` | QSYS2.USER_INFO + SYSTOOLS.SPLIT |
| Default passwords | Ad-hoc SQL (see below) | QSYS2.USER_INFO |
| Inactive privileged accounts | Ad-hoc SQL (see below) | QSYS2.USER_INFO |
| Group profile membership | Ad-hoc SQL (see below) | QSYS2.GROUP_PROFILE_ENTRIES |
| Service account audit | Ad-hoc SQL (see below) | QSYS2.USER_INFO |

## Investigation Procedures

### 1. Default Password Detection

Profiles where the password has never been changed since creation are
likely using the default (often username = password). This is the
single most exploitable identity weakness.

**SQL Pattern** (always verify columns with `describe_sql_object` first):
```sql
SELECT AUTHORIZATION_NAME, STATUS, SPECIAL_AUTHORITIES,
       USER_CREATION_DATE, PASSWORD_CHANGE_DATE, PREVIOUS_SIGNON
FROM QSYS2.USER_INFO
WHERE STATUS = '*ENABLED'
  AND PASSWORD_CHANGE_DATE IS NOT NULL
  AND PASSWORD_CHANGE_DATE = USER_CREATION_DATE
ORDER BY SPECIAL_AUTHORITIES DESC
FETCH FIRST 100 ROWS ONLY
```

**Severity:**
- CRITICAL if profile has *ALLOBJ, *SECADM, or *SAVSYS
- HIGH if profile has any special authority
- MEDIUM for standard profiles

### 2. Inactive Privileged Accounts

Profiles with special authorities that haven't signed on recently.
These are prime targets — compromised credentials persist indefinitely.

**SQL Pattern:**
```sql
SELECT AUTHORIZATION_NAME, SPECIAL_AUTHORITIES, STATUS,
       PREVIOUS_SIGNON, PASSWORD_CHANGE_DATE,
       DAYS(CURRENT_DATE) - DAYS(PREVIOUS_SIGNON) AS DAYS_INACTIVE
FROM QSYS2.USER_INFO
WHERE STATUS = '*ENABLED'
  AND SPECIAL_AUTHORITIES <> '*NONE'
  AND PREVIOUS_SIGNON < CURRENT_DATE - 90 DAYS
ORDER BY DAYS_INACTIVE DESC
FETCH FIRST 100 ROWS ONLY
```

**Severity:**
- CRITICAL if *ALLOBJ and inactive > 180 days
- HIGH if any special authority and inactive > 90 days

### 3. Group Profile Membership Analysis

Group profiles propagate authority to all members. An overly broad
group profile can silently grant excessive access.

**SQL Pattern:**
```sql
SELECT GROUP_PROFILE_NAME, COUNT(*) AS MEMBER_COUNT
FROM QSYS2.GROUP_PROFILE_ENTRIES
GROUP BY GROUP_PROFILE_NAME
ORDER BY MEMBER_COUNT DESC
FETCH FIRST 50 ROWS ONLY
```

Then for large groups, check what authority the group holds:
```sql
SELECT AUTHORIZATION_NAME, SPECIAL_AUTHORITIES, STATUS,
       GROUP_PROFILE_NAME, SUPPLEMENTAL_GROUP_COUNT
FROM QSYS2.USER_INFO
WHERE AUTHORIZATION_NAME IN (
    SELECT GROUP_PROFILE_NAME
    FROM QSYS2.GROUP_PROFILE_ENTRIES
    GROUP BY GROUP_PROFILE_NAME
    HAVING COUNT(*) > 10
)
ORDER BY SPECIAL_AUTHORITIES DESC
```

**Severity:**
- HIGH if a group with >10 members has *ALLOBJ or *SAVSYS
- MEDIUM if a group has *CHANGE authority on production libraries

### 4. Service Account Hygiene

Service accounts (non-interactive) should use PASSWORD(*NOPWD) or
PASSWORD(*NOPWDCHK) and have minimal authority. Interactive passwords
on service accounts are a vector for unauthorized access.

**SQL Pattern:**
```sql
SELECT AUTHORIZATION_NAME, SPECIAL_AUTHORITIES, STATUS,
       PREVIOUS_SIGNON, NO_PASSWORD_INDICATOR, SET_PASSWORD_TO_EXPIRE
FROM QSYS2.USER_INFO
WHERE STATUS = '*ENABLED'
  AND (AUTHORIZATION_NAME LIKE 'Q%'
       OR AUTHORIZATION_NAME LIKE 'SVC%'
       OR AUTHORIZATION_NAME LIKE 'SYS%')
  AND NO_PASSWORD_INDICATOR = 'NO'
ORDER BY SPECIAL_AUTHORITIES DESC
FETCH FIRST 100 ROWS ONLY
```

**Note:** The `LIKE` patterns are heuristic. Report results for review —
the admin knows which profiles are service accounts.

**Severity:**
- HIGH if service account has interactive password + special authorities
- MEDIUM if service account has interactive password but no special authorities

## Gotchas

- **Column availability varies by TR level** — always call `describe_sql_object`
  on QSYS2.USER_INFO before writing SQL. NOT all columns exist on all systems.
- `NO_PASSWORD_INDICATOR` may not exist on older TR levels — fall back to
  checking `PASSWORD_CHANGE_DATE IS NULL`.
- `PREVIOUS_SIGNON IS NULL` means the profile has *never* signed on, which
  is different from "inactive for N days."
- Group profile authority is cumulative — a user inherits from their primary
  group AND all supplemental groups.
