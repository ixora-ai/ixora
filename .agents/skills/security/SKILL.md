---
name: security
description: "Security assessment, vulnerability scanning, user profile analysis, authority management, library list security analysis, and remediation on IBM i using SQL services via ibmi-mcp-server. Use when user asks about: (1) finding users with excessive privileges, (2) identifying *PUBLIC authority exposures, (3) detecting attack vectors (trigger, rename, library list), (4) reviewing adopted authority risks, (5) analyzing library list security, (6) auditing command authorities, (7) generating remediation commands, or (8) any IBM i security assessment task."
---

# IBM i Security Assessment & Vulnerability Analysis

Assess, scan, and remediate security vulnerabilities on IBM i using SQL services against `QSYS2` catalog views, `SYSTOOLS` data marts, and `QSYS2.OBJECT_PRIVILEGES`.

## Available Tools

The `ibmi-mcp-server` should already be connected with two available tools:
- `describe_sql_object`
- `execute_sql`

Use the `describe_sql_object` tool to get information on any IBM i Object, for example, to get column information for a given table, or Function. If you need to write your own SQL statement, make sure to validate SQL objects being referenced with this tool.

Use the `execute_sql` tool to run SQL statements on the IBM i system. This tool only runs read only (`SELECT`) statements.

## Service Selection Guide

### QSYS2.OBJECT_PRIVILEGES
**Purpose:** Query object-level authority settings for any IBM i object

**Use for:**
- Checking *PUBLIC authority on libraries, files, programs, commands
- Identifying objects with excessive permissions
- Reviewing authorization list assignments
- Finding attack vectors (trigger, rename, impersonation)
- Replacing: DSPOBJAUT, EDTOBJAUT

### QSYS2.USER_INFO / USER_INFO_BASIC
**Purpose:** Query user profile attributes and security settings

**Use for:**
- User privilege assessment (special authorities, limited capabilities)
- Password policy compliance (expiration, interval, composition)
- Group profile membership analysis
- Identifying disabled or expired profiles
- Replacing: DSPUSRPRF, WRKUSRPRF

### SYSTOOLS.SPECIAL_AUTHORITY_DATA_MART
**Purpose:** Pre-aggregated view of special authority assignments

**Use for:**
- Finding users with *ALLOBJ, *SAVSYS, *SECADM, *IOSYSCFG
- Special authority audit and reporting
- Compliance checks for least-privilege principle

### QSYS2.LIBRARY_LIST_INFO
**Purpose:** Query the current library list configuration and hierarchy

**Use for:**
- Library list security analysis (system, product, user portions)
- Identifying libraries vulnerable to search path attacks (CWE-427)
- Verifying *PUBLIC authority on library list entries
- Replacing: DSPLIBL

### QSYS2.SYSTEM_VALUE_INFO
**Purpose:** Query system value settings including security-related values

**Use for:**
- Security system value review (QSECURITY, QPWDEXPITV, QMAXSIGN, etc.)
- Library list configuration (QSYSLIBL, QUSRLIBL)
- Audit configuration (QAUDCTL, QAUDLVL)

### QSYS2.PROGRAM_INFO
**Purpose:** Query program attributes including adopted authority settings

**Use for:**
- Finding programs with USRPRF(*OWNER) (adopted authority)
- Privilege escalation risk analysis
- Program attribute auditing

### QSYS2.COMMAND_INFO
**Purpose:** Query command attributes and security settings

**Use for:**
- Identifying commands allowed for limited-capability users
- Command authority review
- Attack vector command analysis

## Key Capabilities

### Vulnerability Assessment
- **User Privilege Scanning** - Identify users with *ALLOBJ, *SAVSYS, *SECADM
- **File Permission Analysis** - Find *PUBLIC read/write/update/delete exposures
- **Attack Vector Detection** - Trigger attacks, rename attacks, library list attacks
- **Impersonation Risk** - User profiles where *PUBLIC is not *EXCLUDE
- **Adopted Authority** - Programs with USRPRF(*OWNER) accessible by *PUBLIC

### Authority Analysis
- **Object Privileges** - Per-object authority for any object type
- **Special Authorities** - *ALLOBJ, *SAVSYS, *SECADM, *JOBCTL, *SPLCTL, *SERVICE, *AUDIT, *IOSYSCFG
- **Public Authority** - Default authority granted to all users
- **Authorization Lists** - Named authority collections applied to objects

### Library List Security
- **Configuration Review** - System (QSYSLIBL) and user (QUSRLIBL) library lists
- **Search Path Analysis** - Identify libraries where *PUBLIC can create objects
- **CHGSYSLIBL Security** - Verify command is restricted to security officers
- **Vulnerability Scanning** - Libraries with *PUBLIC authority beyond *USE

### Audit & Compliance
- **Command Audit Settings** - Verify security-relevant commands have audit logging
- **System Value Review** - Security level, password policies, sign-on restrictions
- **Special Authority Reporting** - Who has what elevated privileges
- **Remediation Tracking** - Generate and review lockdown commands

## Common Use Cases

### 1. Full Security Vulnerability Scan
Run a comprehensive scan covering user privileges, file permissions, attack vectors, and library list security

### 2. User Privilege Assessment
- Identify users with *ALLOBJ or *SAVSYS special authorities
- Find limited-capability users and their allowed commands
- Review group profile memberships and inherited authorities

### 3. *PUBLIC Authority Exposure
- Find database files readable, writable, updatable, or deletable by *PUBLIC
- Identify libraries where *PUBLIC has excessive authority
- Review *PUBLIC authority on security-sensitive commands

### 4. Attack Vector Analysis
- Detect files exposed to trigger attacks (*PUBLIC can read + alter/manage)
- Identify rename attack vulnerabilities (*PUBLIC has object management)
- Find library list attack vectors (system libraries allowing table creation)
- Locate adopted authority programs accessible by *PUBLIC

### 5. Library List Security Assessment
- Review system and user library list configurations
- Verify CHGSYSLIBL command is secured (*PUBLIC = *EXCLUDE)
- Identify libraries with *PUBLIC authority beyond *USE
- Analyze complete library list security posture

### 6. Impersonation Risk Assessment
- Find user profiles where *PUBLIC authority is not *EXCLUDE
- Generate GRTOBJAUT commands to lock down vulnerable profiles
- Assess risk levels based on profile privileges

### 7. Command Security Review
- Check *PUBLIC authority on dangerous commands (ADDPFTRG, CRTPGM, SAVOBJ, etc.)
- Verify command audit settings for security-relevant commands
- Identify commands that limited-capability users can execute

### 8. Adopted Authority Risk Analysis
- Find programs using USRPRF(*OWNER) in non-system libraries
- Verify *PUBLIC authority on adopted authority programs
- Identify privilege escalation paths

### 9. Security System Value Review
- Check QSECURITY level, QPWDEXPITV, QMAXSIGN, QMAXSGNACN
- Review audit control settings (QAUDCTL, QAUDLVL)
- Verify password composition rules (QPWDRQDDIF, QPWDMINLEN, etc.)

### 10. Remediation Command Generation
- Generate GRTOBJAUT commands for impersonation lockdown
- Preview remediation actions before execution
- Verify post-remediation security posture

### 11. Compliance Reporting
- Generate executive-level security posture summaries
- Count and classify findings by severity (CRITICAL, HIGH, MEDIUM, LOW)
- Track remediation progress over time

## Key SQL Views and Services

### QSYS2.OBJECT_PRIVILEGES
- **SYSTEM_OBJECT_SCHEMA** - Library containing the object
- **SYSTEM_OBJECT_NAME** - Object name
- **OBJECT_TYPE** - *LIB, *FILE, *PGM, *SRVPGM, *CMD, *USRPRF, etc.
- **AUTHORIZATION_NAME / USER_NAME** - User or *PUBLIC
- **OBJECT_AUTHORITY** - *ALL, *CHANGE, *USE, *EXCLUDE, *AUTL
- **OBJECT_OPERATIONAL** - YES/NO
- **OBJECT_MANAGEMENT** - YES/NO
- **OBJECT_ALTER** - YES/NO
- **DATA_READ** - YES/NO
- **DATA_ADD** - YES/NO
- **DATA_UPDATE** - YES/NO
- **DATA_DELETE** - YES/NO
- **DATA_EXECUTE** - YES/NO

### QSYS2.USER_INFO_BASIC
- **AUTHORIZATION_NAME** - User profile name
- **STATUS** - *ENABLED, *DISABLED
- **PREVIOUS_SIGNON** - Last sign-on timestamp
- **SPECIAL_AUTHORITIES** - Special authorities held
- **USER_CLASS_NAME** - *SECOFR, *SECADM, *PGMR, *SYSOPR, *USER
- **LIMIT_CAPABILITIES** - *YES, *PARTIAL, *NO
- **GROUP_PROFILE_NAME** - Primary group profile

### QSYS2.LIBRARY_LIST_INFO
- **ORDINAL_POSITION** - Position in library list
- **SYSTEM_SCHEMA_NAME** - Library name
- **TYPE** - SYSTEM, PRODUCT, CURRENT, USER
- **SCHEMA_NAME** - SQL schema name

### QSYS2.SYSTEM_VALUE_INFO
- **SYSTEM_VALUE_NAME** - System value name
- **SYSTEM_VALUE** - Current value
- **CURRENT_NUMERIC_VALUE** - Numeric representation

## CL Command Migration

| CL Command | SQL Service |
|------------|-------------|
| DSPUSRPRF | QSYS2.USER_INFO / USER_INFO_BASIC |
| WRKUSRPRF | QSYS2.USER_INFO_BASIC + WHERE filters |
| DSPOBJAUT | QSYS2.OBJECT_PRIVILEGES() |
| EDTOBJAUT | QSYS2.OBJECT_PRIVILEGES() (read-only) |
| WRKOBJAUT | QSYS2.OBJECT_PRIVILEGES() |
| DSPLIBL | QSYS2.LIBRARY_LIST_INFO |
| DSPSYSVAL | QSYS2.SYSTEM_VALUE_INFO |
| DSPAUTL | QSYS2.AUTHORIZATION_LIST_INFO |
| DSPPGM (USRPRF) | QSYS2.PROGRAM_INFO |
| DSPCMD | QSYS2.COMMAND_INFO |

## Best Practices

1. **Start with assessment** - Always run read-only scans before any remediation
2. **Use *PUBLIC as baseline** - Check *PUBLIC authority first; it applies to every user on the system
3. **Exclude system profiles** - Filter out QDBSHR, QDBSHRDO, QDOC, QTMPLPD when scanning user profiles
4. **Check adopted authority** - Programs with USRPRF(*OWNER) are privilege escalation targets if *PUBLIC can call them
5. **Verify library list security** - System and product libraries should restrict *PUBLIC to *USE at most
6. **Audit dangerous commands** - Verify ADDPFTRG, CRTPGM, CRTSRVPGM, SAVOBJ, SAVLIB have audit logging enabled
7. **Classify by severity** - Use CRITICAL/HIGH/MEDIUM/LOW ratings to prioritize remediation
8. **Preview before remediation** - Always generate and review commands before executing lockdown procedures
9. **Verify CHGSYSLIBL** - The Change System Library List command should have *PUBLIC = *EXCLUDE
10. **Use LATERAL joins** - When correlating library list entries with object privileges, use LATERAL for per-library analysis

## Quick Examples

### Find users with *ALLOBJ or *SAVSYS
```sql
SELECT *
  FROM systools.special_authority_data_mart
  WHERE special_authority IN ('*ALLOBJ', '*SAVSYS')
  ORDER BY user_name;
```

### Find database files readable by *PUBLIC
```sql
WITH libs (lib_name) AS (
  SELECT object_name
    FROM qsys2.object_privileges
    WHERE system_object_schema = 'QSYS'
      AND object_type = '*LIB'
      AND user_name = '*PUBLIC'
      AND data_execute = 'YES'
)
SELECT system_object_schema, object_name, object_authority
  FROM libs, qsys2.object_privileges
  WHERE system_object_schema = lib_name
    AND object_type = '*FILE'
    AND user_name = '*PUBLIC'
    AND data_read = 'YES'
    AND object_operational = 'YES';
```

### Find user profiles vulnerable to impersonation
```sql
SELECT object_name AS user_name, object_authority, owner
  FROM qsys2.object_privileges
  WHERE system_object_schema = 'QSYS'
    AND object_type = '*USRPRF'
    AND object_name NOT IN ('QDBSHR', 'QDBSHRDO', 'QDOC', 'QTMPLPD')
    AND user_name = '*PUBLIC'
    AND object_authority <> '*EXCLUDE';
```

### Check CHGSYSLIBL command security
```sql
SELECT object_authority
  FROM qsys2.object_privileges
  WHERE system_object_schema = 'QSYS'
    AND system_object_name = 'CHGSYSLIBL'
    AND object_type = '*CMD'
    AND authorization_name = '*PUBLIC';
```

### Find vulnerable libraries in library list
```sql
SELECT libl.system_schema_name AS lib_name, priv.object_authority
  FROM qsys2.library_list_info libl, LATERAL (
         SELECT *
           FROM TABLE (
               qsys2.object_privileges(
                 system_object_schema => 'QSYS',
                 system_object_name => system_schema_name,
                 object_type => '*LIB')
             )
       ) priv
  WHERE priv.authorization_user = '*PUBLIC'
    AND priv.object_authority <> '*USE'
    AND libl.system_schema_name NOT IN ('QTEMP');
```

### Find adopted authority programs with *PUBLIC access
```sql
WITH adopt_pgms(lib_name, pgm_name, obj_type) AS (
  SELECT program_library, program_name, object_type
    FROM qsys2.program_info
    WHERE program_library NOT LIKE 'Q%'
      AND program_library NOT LIKE 'SYS%'
      AND user_profile = '*OWNER'
)
SELECT lib_name, pgm_name, obj_type, object_authority AS public_authority
  FROM adopt_pgms, LATERAL (
         SELECT *
           FROM TABLE (qsys2.object_privileges(
                  system_object_schema => lib_name,
                  system_object_name => pgm_name,
                  object_type => obj_type))
       )
  WHERE authorization_user = '*PUBLIC'
    AND object_authority NOT IN ('*EXCLUDE', '*AUTL')
  ORDER BY lib_name, pgm_name;
```

### Check *PUBLIC authority on dangerous commands
```sql
SELECT object_name, object_type, object_authority
  FROM qsys2.object_privileges
  WHERE system_object_schema = 'QSYS'
    AND object_type = '*CMD'
    AND object_name IN ('ADDPFTRG', 'CRTPGM', 'CRTSRVPGM', 'SAVOBJ', 'SAVLIB', 'CRTDUPOBJ', 'CPYF')
    AND user_name = '*PUBLIC';
```

### Review security-related system values
```sql
SELECT system_value_name, system_value
  FROM qsys2.system_value_info
  WHERE system_value_name IN (
    'QSECURITY', 'QPWDEXPITV', 'QMAXSIGN', 'QMAXSGNACN',
    'QAUDCTL', 'QAUDLVL', 'QPWDMINLEN', 'QPWDMAXLEN',
    'QPWDRQDDIF', 'QLMTSECOFR', 'QRETSVRSEC', 'QRMTSIGN'
  )
  ORDER BY system_value_name;
```

## Reference Documentation

- [Vulnerability Assessment Tools](./references/vulnerability-assessment-tools.md) - Complete security-ops tool definitions and SQL
- [Library List Security Tools](./references/library-list-security-tools.md) - Complete library list tool definitions and SQL
- [Example SQL Patterns](./references/security-assessment.sql) - Working security query examples
- [IBM OBJECT_PRIVILEGES](https://www.ibm.com/docs/en/i/7.5?topic=services-object-privileges-view) - Object privilege catalog view
- [IBM USER_INFO](https://www.ibm.com/docs/en/i/7.5?topic=services-user-info-view) - User profile catalog view
- [IBM LIBRARY_LIST_INFO](https://www.ibm.com/docs/en/i/7.5?topic=services-library-list-info-view) - Library list catalog view
