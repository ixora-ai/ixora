#!/bin/sh
# Runs once, on the first start of an empty data volume, after 01-support.sql.
# Creates the read-only login support_ro with the password from
# SUPPORT_RO_PASSWORD (compose passes it in).
set -eu
mysql --protocol=socket -uroot -p"$MYSQL_ROOT_PASSWORD" <<SQL
CREATE USER 'support_ro'@'%' IDENTIFIED BY '${SUPPORT_RO_PASSWORD}';
GRANT SELECT, SHOW VIEW ON support.* TO 'support_ro'@'%';
-- The Toolbox monitor toolset reads the process list and performance_schema.
-- PROCESS shows other sessions' queries; it grants no write privilege.
GRANT PROCESS ON *.* TO 'support_ro'@'%';
GRANT SELECT ON performance_schema.* TO 'support_ro'@'%';
-- The monitor tool list_table_stats reads a sys view that calls the
-- sys formatting functions: SELECT and EXECUTE on sys, no write privilege.
GRANT SELECT, EXECUTE ON sys.* TO 'support_ro'@'%';
SQL
