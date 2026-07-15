--
-- System Audit SQL
--
-- Working SQL examples for system security baseline assessment and
-- SQL injection detection.
--
-- Topics covered:
--   - System value baseline checks
--   - SQL injection detection via qsys2.parse_statement() table function (run via validate_and_run_sql)
--   - Wrapped procedure discovery
--
stop;
-- =============================================================================================
-- System Value Baseline Check
-- Query current security-related system values and compare against recommendations.
-- =============================================================================================
SELECT system_value_name, current_character_value, current_numeric_value
  FROM QSYS2.SYSTEM_VALUE_INFO
  WHERE system_value_name IN (
    'QSECURITY', 'QCRTAUT', 'QPWDLVL', 'QAUDCTL', 'QAUDLVL',
    'QMAXSIGN', 'QINACTITV', 'QLMTSECOFR', 'QLMTDEVSSN'
  )
  ORDER BY system_value_name;
stop;
-- =============================================================================================
-- SQL Injection Detection: qsys2.parse_statement() table function
-- Run via validate_and_run_sql to analyze suspicious SQL for embedded function calls like qsys2.qcmdexc.
-- If parse_statement reveals embedded qcmdexc calls, the SQL is an injection vector.
-- =============================================================================================
SELECT * FROM TABLE(qsys2.parse_statement(
  'SELECT col1, qsys2.qcmdexc(''DLTLIB TOYSTORE'') FROM table'));
stop;
-- =============================================================================================
-- SQL Injection Detection: Predicate injection example
-- WHERE clause embedding qsys2.qcmdexc via user input concatenation.
-- =============================================================================================
SELECT * FROM TABLE(qsys2.parse_statement(
  'SELECT * FROM mytable WHERE name = '''' OR 1=qsys2.qcmdexc(''CHGUSRPRF USRPRF(X) SPCAUT(*ALLOBJ)'') OR ''''='''''));
stop;
-- =============================================================================================
-- Audit Prerequisites Check
-- Verify that auditing is active before attempting audit journal queries.
-- =============================================================================================
SELECT system_value_name, current_character_value
  FROM QSYS2.SYSTEM_VALUE_INFO
  WHERE system_value_name IN ('QAUDCTL', 'QAUDLVL')
  ORDER BY system_value_name;
stop;
