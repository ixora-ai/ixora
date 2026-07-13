--
-- Audit Journal Analysis SQL
--
-- Working SQL examples for querying the IBM i audit journal (QAUDJRN)
-- via SYSTOOLS table functions.
--
-- Topics covered:
--   - Prerequisite checks (is auditing active?)
--   - High-priority entry types (AF, PS, SV, PW, CA, CP, AP)
--   - Impersonation investigation queries
--   - Configuration drift detection
--
stop;
-- =============================================================================================
-- Prerequisites: Verify auditing is active
-- QAUDCTL must include *AUDLVL, QAUDLVL must include relevant entry types.
-- =============================================================================================
SELECT system_value_name, current_character_value
  FROM QSYS2.SYSTEM_VALUE_INFO
  WHERE system_value_name IN ('QAUDCTL', 'QAUDLVL')
  ORDER BY system_value_name;
stop;
-- =============================================================================================
-- AF — Authority Failures (last 24 hours)
-- Detect brute force attempts or unauthorized access patterns.
-- =============================================================================================
SELECT * FROM TABLE(SYSTOOLS.AUDIT_JOURNAL_AF(
  STARTING_TIMESTAMP => CURRENT_TIMESTAMP - 24 HOURS
)) ORDER BY ENTRY_TIMESTAMP DESC FETCH FIRST 100 ROWS ONLY;
stop;
-- =============================================================================================
-- PS — Profile Swap Events (last 7 days)
-- Detect impersonation attacks via QSYGETPH/QWTSETP APIs.
-- =============================================================================================
SELECT * FROM TABLE(SYSTOOLS.AUDIT_JOURNAL_PS(
  STARTING_TIMESTAMP => CURRENT_TIMESTAMP - 7 DAYS
)) ORDER BY ENTRY_TIMESTAMP DESC;
stop;
-- =============================================================================================
-- SV — System Value Changes (last 30 days)
-- Detect security configuration drift.
-- =============================================================================================
SELECT * FROM TABLE(SYSTOOLS.AUDIT_JOURNAL_SV(
  STARTING_TIMESTAMP => CURRENT_TIMESTAMP - 30 DAYS
)) ORDER BY ENTRY_TIMESTAMP DESC;
stop;
-- =============================================================================================
-- PW — Password Events (last 7 days)
-- Investigate sign-on failures, password changes, account lockouts.
-- =============================================================================================
SELECT * FROM TABLE(SYSTOOLS.AUDIT_JOURNAL_PW(
  STARTING_TIMESTAMP => CURRENT_TIMESTAMP - 7 DAYS
)) ORDER BY ENTRY_TIMESTAMP DESC;
stop;
-- =============================================================================================
-- CA — Authority Changes (last 7 days)
-- Track GRTOBJAUT/RVKOBJAUT operations.
-- =============================================================================================
SELECT * FROM TABLE(SYSTOOLS.AUDIT_JOURNAL_CA(
  STARTING_TIMESTAMP => CURRENT_TIMESTAMP - 7 DAYS
)) ORDER BY ENTRY_TIMESTAMP DESC;
stop;
-- =============================================================================================
-- CP — User Profile Changes (last 30 days)
-- Track CHGUSRPRF operations — special authority grants, status changes.
-- =============================================================================================
SELECT * FROM TABLE(SYSTOOLS.AUDIT_JOURNAL_CP(
  STARTING_TIMESTAMP => CURRENT_TIMESTAMP - 30 DAYS
)) ORDER BY ENTRY_TIMESTAMP DESC;
stop;
-- =============================================================================================
-- AP — Adopted Authority Usage (last 7 days)
-- Identify which programs run under adopted authority and how frequently.
-- =============================================================================================
SELECT * FROM TABLE(SYSTOOLS.AUDIT_JOURNAL_AP(
  STARTING_TIMESTAMP => CURRENT_TIMESTAMP - 7 DAYS
)) ORDER BY ENTRY_TIMESTAMP DESC;
stop;
