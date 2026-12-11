#!/bin/sh
# Runs once, on the first start of an empty data volume, after 02-users.sh.
# Creates the login support_member (SELECT on support), with the password
# from SUPPORT_MEMBER_PASSWORD (compose passes it in). A member's own
# personal connection uses it (README, "Connections"). On a volume seeded
# before this file existed, run seed/add_member_logins.sh instead.
set -eu
mysql --protocol=socket -uroot -p"$MYSQL_ROOT_PASSWORD" <<SQL
CREATE USER 'support_member'@'%' IDENTIFIED BY '${SUPPORT_MEMBER_PASSWORD}';
GRANT SELECT ON support.* TO 'support_member'@'%';
SQL
