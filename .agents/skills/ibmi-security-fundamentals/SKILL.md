---
name: ibmi-security-fundamentals
description: >
  IBM i security domain knowledge: security levels, special authorities, *PUBLIC
  authority types, key system values, and core security concepts (adopted authority,
  library list resolution, profile swap, exit programs). Use when you need to
  reason about IBM i security mechanics, interpret authority settings, or explain
  IBM i security behavior to users.
---

# IBM i Security Fundamentals

Core domain knowledge for reasoning about IBM i security findings.

## Security Levels

The system security level (QSECURITY) determines how aggressively the OS
enforces authority checking.

| Level | Name | Description |
|-------|------|-------------|
| 10 | No security | No password required, no authority checking. Obsolete. |
| 20 | Sign-on security | Passwords required but no resource security enforcement. |
| 30 | Resource security (default) | Password + default authority checking. *PUBLIC authorities enforced. |
| 40 | Enhanced integrity | Level 30 + integrity protection. Prevents some pointer manipulation. |
| 50 | Enhanced integrity + C2 | Level 40 + enhanced C2-level auditing. Highest standard level. |

**Recommendation:** Level 40 minimum for production. Level 50 for regulated environments.

## Special Authorities

Special authorities grant system-wide capabilities that bypass normal object
authority checking. Any profile with these is a high-value target.

| Authority | Risk | Description |
|-----------|------|-------------|
| *ALLOBJ | CRITICAL | Bypasses all object authority checking. Equivalent to root. |
| *SECADM | CRITICAL | Can manage user profiles and security configuration. |
| *SAVSYS | HIGH | Can save/restore any object. Enables data exfiltration. |
| *JOBCTL | HIGH | Can manage any job on the system. Enables session manipulation. |
| *SPLCTL | MEDIUM | Can manage any spooled file. Potential data exposure. |
| *SERVICE | MEDIUM | Can use service tools. Enables low-level system access. |
| *AUDIT | HIGH | Can manage auditing. Could disable security monitoring. |
| *IOSYSCFG | HIGH | Can change system configuration. Enables security weakening. |

## *PUBLIC Authority Types

*PUBLIC authority defines the default access for any authenticated user who
doesn't have explicit or group-based authority to an object.

| Authority | Risk | Description |
|-----------|------|-------------|
| *ALL | CRITICAL | Full control — read, write, delete, alter, manage, execute |
| *CHANGE | HIGH | Read + write + delete + execute. No alter/manage. |
| *USE | MEDIUM | Read + execute only. Minimum useful authority. |
| *EXCLUDE | NONE | No access. The secure default for sensitive objects. |

## Key System Values

| System Value | Recommended | Description |
|-------------|-------------|-------------|
| QSECURITY | 40 or 50 | System security level |
| QPWDLVL | 3 | Password level (3 = case-sensitive, long passwords) |
| QAUDCTL | *AUDLVL *OBJAUD *NOQTEMP | Audit control activation |
| QAUDLVL | *AUTFAIL *CREATE *DELETE *PGMADP *SAVRST *SECURITY *SERVICE *SYSMGT | System audit level |
| QCRTAUT | *USE or *EXCLUDE | Default public authority for new objects |
| QLMTDEVSSN | 1 | Limit device sessions per user |
| QLMTSECOFR | 1 | Limit QSECOFR to specific devices |
| QINACTITV | 15-30 | Inactive job timeout (minutes) |
| QMAXSIGN | 3-5 | Maximum sign-on attempts before disabling |

## Core Concepts

### Adopted Authority
When a program runs with USRPRF(*OWNER), it temporarily gains the owner's
authority. This is the IBM i equivalent of setuid — powerful but dangerous if
*PUBLIC can execute the program. USRPRF(*OWNER) is the default for ILE programs,
so many programs adopt unknowingly.

### Authorization Lists
Named lists of users and their authorities. The recommended way to manage group
access instead of direct *PUBLIC grants. Objects are secured to an authorization
list; users are added/removed from the list.

### Library List Resolution
IBM i resolves unqualified object references by searching the library list in
order: QSYS -> system list -> current library -> user list. Objects found first
in the list take precedence. This is why *ADD authority on system libraries is
critical — it allows attackers to shadow legitimate objects.

### Profile Swap
APIs (QSYGETPH/QWTSETP) allow programs to switch the current thread's identity.
If *PUBLIC has *USE on a profile, swapping may not require the password. This is
the mechanism behind impersonation attacks. QSECURITY level 40+ provides some
swap protection.

### Exit Programs
Registered callback programs that execute at system events (sign-on, network
access, FTP, ODBC, etc.). Essential detective control but can be bypassed if not
properly secured. Check via QSYS2.EXIT_PROGRAM_INFO.
