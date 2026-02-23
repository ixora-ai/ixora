--
-- Author: Scott Forstie (adapted for Ixora)
-- Date:   February, 2026
--
--
-- Security Assessment and Vulnerability Analysis
--
-- This collection demonstrates how to use Db2 for i SQL services
-- to perform comprehensive security assessments on IBM i systems.
--
-- Topics covered:
--   - User profile and privilege analysis
--   - *PUBLIC authority exposure
--   - Attack vector detection (trigger, rename, library list)
--   - Adopted authority risks
--   - Library list security
--   - System value security review
--   - Command authority auditing
--
-- For both QSYS2 catalog views and SYSTOOLS data marts, it is a best practice
-- to use the UDTF filter parameters when available for optimal performance.
--
stop;
--
-- IBM i Security SQL Services reference pages:
--
-- OBJECT_PRIVILEGES
-- https://www.ibm.com/docs/en/i/7.5?topic=services-object-privileges-view
--
-- USER_INFO / USER_INFO_BASIC
-- https://www.ibm.com/docs/en/i/7.5?topic=services-user-info-view
--
-- LIBRARY_LIST_INFO
-- https://www.ibm.com/docs/en/i/7.5?topic=services-library-list-info-view
--
-- SYSTEM_VALUE_INFO
-- https://www.ibm.com/docs/en/i/7.5?topic=services-system-value-info-view
--
stop;
-- =============================================================================================
-- =============================================================================================
--                          User Profile & Privilege Analysis
-- =============================================================================================
-- =============================================================================================

--
-- Find users with *ALLOBJ or *SAVSYS special authorities
-- These users can access any Db2 for i data on the system
--
SELECT *
  FROM systools.special_authority_data_mart
  WHERE special_authority IN ('*ALLOBJ', '*SAVSYS')
  ORDER BY user_name;
stop;

--
-- Review all special authority assignments across the system
-- Use to audit who holds elevated privileges
--
SELECT user_name, special_authority, user_class_name, status
  FROM systools.special_authority_data_mart
  ORDER BY special_authority, user_name;
stop;

--
-- Identify users configured with limited capabilities
-- Limited-capability users have restricted command access
--
SELECT authorization_name, status, user_class_name,
       limit_capabilities, group_profile_name, special_authorities
  FROM qsys2.user_info_basic
  WHERE limit_capabilities = '*YES'
  ORDER BY authorization_name;
stop;

--
-- Find enabled user profiles that have never signed on
-- These dormant accounts may be security risks
--
SELECT authorization_name, status, user_class_name,
       creation_timestamp, special_authorities
  FROM qsys2.user_info_basic
  WHERE status = '*ENABLED'
    AND previous_signon IS NULL
  ORDER BY creation_timestamp;
stop;

--
-- Identify *SECOFR class users — these have the highest privilege level
--
SELECT authorization_name, status, special_authorities,
       previous_signon, group_profile_name
  FROM qsys2.user_info_basic
  WHERE user_class_name = '*SECOFR'
  ORDER BY authorization_name;
stop;

-- =============================================================================================
-- =============================================================================================
--                          *PUBLIC Authority Exposure
-- =============================================================================================
-- =============================================================================================

--
-- Find user profiles vulnerable to impersonation
-- Profiles where *PUBLIC authority is not *EXCLUDE
--
SELECT object_name AS user_name, object_authority, owner
  FROM qsys2.object_privileges
  WHERE system_object_schema = 'QSYS'
    AND object_type = '*USRPRF'
    AND object_name NOT IN ('QDBSHR', 'QDBSHRDO', 'QDOC', 'QTMPLPD')
    AND user_name = '*PUBLIC'
    AND object_authority <> '*EXCLUDE';
stop;

--
-- List database files that *PUBLIC can read
-- Scans all libraries where *PUBLIC has execute authority
--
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
    AND object_operational = 'YES'
    AND ('PF' = (SELECT objattribute
                   FROM TABLE (qsys2.object_statistics(lib_name, '*FILE', object_name))));
stop;

--
-- List database files that *PUBLIC can insert rows into
--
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
    AND data_add = 'YES'
    AND ('PF' = (SELECT objattribute
                   FROM TABLE (qsys2.object_statistics(lib_name, '*FILE', object_name))));
stop;

--
-- Check *PUBLIC authority on dangerous commands
-- These commands are potential attack vectors for privilege escalation or data exfiltration
--
SELECT object_name, object_type, object_authority
  FROM qsys2.object_privileges
  WHERE system_object_schema = 'QSYS'
    AND object_type = '*CMD'
    AND object_name IN ('ADDPFTRG', 'CRTPGM', 'CRTSRVPGM', 'SAVOBJ', 'SAVLIB', 'CRTDUPOBJ', 'CPYF')
    AND user_name = '*PUBLIC';
stop;

-- =============================================================================================
-- =============================================================================================
--                          Attack Vector Detection
-- =============================================================================================
-- =============================================================================================

--
-- Files exposed to trigger attacks
-- *PUBLIC can read AND has alter/management authority on the file
--
WITH libs (lib_name) AS (
  SELECT object_name
    FROM qsys2.object_privileges
    WHERE system_object_schema = 'QSYS'
      AND object_type = '*LIB'
      AND user_name = '*PUBLIC'
      AND data_execute = 'YES'
)
SELECT system_object_schema, object_name, object_authority,
       object_alter, object_management
  FROM libs, qsys2.object_privileges
  WHERE system_object_schema = lib_name
    AND object_type = '*FILE'
    AND user_name = '*PUBLIC'
    AND data_read = 'YES'
    AND object_operational = 'YES'
    AND (object_alter = 'YES' OR object_management = 'YES')
    AND ('PF' = (SELECT objattribute
                   FROM TABLE (qsys2.object_statistics(lib_name, '*FILE', object_name))));
stop;

--
-- Files exposed to rename attacks
-- *PUBLIC has execute+update on library AND management+operational on file
--
WITH libs (lib_name) AS (
  SELECT object_name
    FROM qsys2.object_privileges
    WHERE system_object_schema = 'QSYS'
      AND object_type = '*LIB'
      AND authorization_name = '*PUBLIC'
      AND data_execute = 'YES'
      AND data_update = 'YES'
)
SELECT lib_name, priv.object_name, priv.object_authority,
       priv.object_management, priv.object_operational
  FROM libs, LATERAL (
         SELECT *
           FROM qsys2.object_privileges
           WHERE system_object_schema = lib_name
             AND object_type = '*FILE'
             AND authorization_name = '*PUBLIC'
             AND object_management = 'YES'
             AND object_operational = 'YES'
             AND ('PF' = (SELECT objattribute
                            FROM TABLE (qsys2.object_statistics(lib_name, '*FILE', object_name))))
       ) priv;
stop;

--
-- System/product libraries where *PUBLIC can create tables
-- Exposes system to library list (search path) attacks — CWE-427
--
SELECT lib.system_schema_name, lib.type, priv.object_authority,
       priv.data_add, priv.data_execute, priv.object_operational
  FROM qsys2.library_list_info lib, LATERAL (
         SELECT *
           FROM qsys2.object_privileges
           WHERE system_object_schema = 'QSYS'
             AND system_object_name = lib.system_schema_name
             AND object_type = '*LIB'
       ) priv
  WHERE lib.type NOT IN ('USER')
    AND authorization_name = '*PUBLIC'
    AND object_operational = 'YES'
    AND data_read = 'YES'
    AND data_add = 'YES'
    AND data_execute = 'YES';
stop;

--
-- Programs using adopted authority (USRPRF=*OWNER) that *PUBLIC can call
-- These are privilege escalation targets
--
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
  ORDER BY lib_name, pgm_name, obj_type;
stop;

-- =============================================================================================
-- =============================================================================================
--                          Library List Security
-- =============================================================================================
-- =============================================================================================

--
-- Review the complete library list with ordinal position
--
SELECT ordinal_position, system_schema_name, type, schema_name
  FROM qsys2.library_list_info
  ORDER BY ordinal_position;
stop;

--
-- Check if CHGSYSLIBL command is properly secured
-- *PUBLIC should have *EXCLUDE authority
--
SELECT object_authority
  FROM qsys2.object_privileges
  WHERE system_object_schema = 'QSYS'
    AND system_object_name = 'CHGSYSLIBL'
    AND object_type = '*CMD'
    AND authorization_name = '*PUBLIC';
stop;

--
-- Find libraries in the library list where *PUBLIC has more than *USE authority
-- These are potential targets for search path element attacks
--
SELECT libl.system_schema_name AS lib_name, libl.type,
       priv.object_authority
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
stop;

--
-- Comprehensive library list security analysis
-- Shows *PUBLIC authority for every library in the list
--
SELECT libl.ordinal_position, libl.system_schema_name, libl.type,
       priv.object_authority, priv.data_read, priv.data_add,
       priv.data_update, priv.data_delete, priv.data_execute,
       priv.object_operational, priv.object_management, priv.object_alter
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
  ORDER BY libl.ordinal_position;
stop;

-- =============================================================================================
-- =============================================================================================
--                          System Value Security Review
-- =============================================================================================
-- =============================================================================================

--
-- Review security-related system values
-- Covers security level, password policy, sign-on restrictions, and audit settings
--
SELECT system_value_name, system_value
  FROM qsys2.system_value_info
  WHERE system_value_name IN (
    'QSECURITY',    -- System security level (20, 30, 40, 50)
    'QPWDEXPITV',   -- Password expiration interval (days)
    'QPWDMINLEN',   -- Minimum password length
    'QPWDMAXLEN',   -- Maximum password length
    'QPWDRQDDIF',   -- Require different password
    'QMAXSIGN',     -- Maximum sign-on attempts
    'QMAXSGNACN',   -- Action when max sign-on exceeded
    'QLMTSECOFR',   -- Limit security officer device access
    'QRETSVRSEC',   -- Retain server security data
    'QRMTSIGN',     -- Remote sign-on control
    'QAUDCTL',      -- Audit control
    'QAUDLVL'       -- Audit level
  )
  ORDER BY system_value_name;
stop;

--
-- Check the system security level
-- Level 40 or 50 recommended for production systems
--
SELECT system_value_name, current_numeric_value AS security_level,
       CASE current_numeric_value
         WHEN 20 THEN 'Resource security - minimal protection'
         WHEN 30 THEN 'Password security - no integrity protection'
         WHEN 40 THEN 'Integrity protection - recommended minimum'
         WHEN 50 THEN 'Enhanced integrity - highest security'
         ELSE 'Unknown level'
       END AS description
  FROM qsys2.system_value_info
  WHERE system_value_name = 'QSECURITY';
stop;

-- =============================================================================================
-- =============================================================================================
--                          Command Audit & Remediation
-- =============================================================================================
-- =============================================================================================

--
-- Check audit settings for security-relevant commands
-- Commands with *NONE audit are not being logged
--
SELECT objname AS command_name, object_audit,
       CASE object_audit
         WHEN '*NONE' THEN 'NOT AUDITED - consider enabling'
         WHEN '*USRPRF' THEN 'Audited per user profile settings'
         WHEN '*CHANGE' THEN 'Audited on changes'
         WHEN '*ALL' THEN 'Fully audited'
         ELSE object_audit
       END AS audit_status
  FROM TABLE (qsys2.object_statistics('QSYS', '*CMD'))
  WHERE objname IN ('ADDPFTRG', 'CRTPGM', 'CRTSRVPGM', 'SAVOBJ', 'SAVLIB', 'CRTDUPOBJ', 'CPYF');
stop;

--
-- Generate GRTOBJAUT commands to lock down impersonation-vulnerable profiles
-- This produces CL command strings — does NOT execute them
--
SELECT 'QSYS/GRTOBJAUT OBJ(' CONCAT object_name
       CONCAT ') OBJTYPE(*USRPRF) USER(*PUBLIC) AUT(*EXCLUDE)' AS lockdown_command
  FROM qsys2.object_privileges
  WHERE system_object_schema = 'QSYS'
    AND object_type = '*USRPRF'
    AND user_name = '*PUBLIC'
    AND object_name NOT IN ('QDBSHR', 'QDBSHRDO', 'QDOC', 'QTMPLPD')
    AND object_authority <> '*EXCLUDE';
stop;

--
-- Commands allowed for users with limited capabilities
-- Review which commands are available even to restricted users
--
SELECT command_name, command_library, command_processing_program,
       command_processing_program_library, allow_limited_user
  FROM qsys2.command_info
  WHERE allow_limited_user = 'YES'
  ORDER BY command_library, command_name;
stop;

--
-- Summary count: security findings by category
-- Use as an executive dashboard query
--
WITH
  impersonation_count AS (
    SELECT COUNT(*) AS cnt
      FROM qsys2.object_privileges
      WHERE system_object_schema = 'QSYS'
        AND object_type = '*USRPRF'
        AND object_name NOT IN ('QDBSHR', 'QDBSHRDO', 'QDOC', 'QTMPLPD')
        AND user_name = '*PUBLIC'
        AND object_authority <> '*EXCLUDE'
  ),
  allobj_count AS (
    SELECT COUNT(DISTINCT user_name) AS cnt
      FROM systools.special_authority_data_mart
      WHERE special_authority = '*ALLOBJ'
  ),
  vulnerable_libs AS (
    SELECT COUNT(*) AS cnt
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
        AND libl.system_schema_name NOT IN ('QTEMP')
  )
SELECT 'Profiles vulnerable to impersonation' AS finding, cnt AS count FROM impersonation_count
UNION ALL
SELECT 'Users with *ALLOBJ authority', cnt FROM allobj_count
UNION ALL
SELECT 'Libraries with excessive *PUBLIC authority', cnt FROM vulnerable_libs;
stop;
