#!/bin/sh
# Create the member logins shop_member (Postgres) and support_member (MySQL)
# on the running demo databases, whose volumes were seeded before
# seed/postgres/02-members.sh and seed/mysql/03-members.sh existed. It can run
# again: an existing login gets its password and grants set again.
#
# The passwords are TB_SHOP_MEMBER_PASSWORD and TB_SUPPORT_MEMBER_PASSWORD in
# dev/ixora-tb/tb.env. The script prints neither: each goes to the database
# on stdin, never on a command line.
set -eu

here=$(cd "$(dirname "$0")" && pwd)
env_file="$here/../tb.env"

value() {
  found=$(grep "^$1=" "$env_file" | tail -n 1 | cut -d= -f2-)
  if [ -z "$found" ]; then
    echo "add_member_logins: set $1 in dev/ixora-tb/tb.env" >&2
    exit 1
  fi
  printf '%s' "$found"
}

shop_pw=$(value TB_SHOP_MEMBER_PASSWORD)
support_pw=$(value TB_SUPPORT_MEMBER_PASSWORD)

# Postgres: the local socket needs no password inside the container.
docker exec -i tb-demo-pg psql -q -v ON_ERROR_STOP=1 -U postgres -d shop <<SQL
\\set member_pw '$shop_pw'
SELECT 'CREATE ROLE shop_member LOGIN'
 WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'shop_member')
\\gexec
ALTER ROLE shop_member LOGIN PASSWORD :'member_pw';
GRANT USAGE ON SCHEMA public TO shop_member;
GRANT SELECT ON customers, products, orders, order_items TO shop_member;
SQL
echo "tb-demo-pg: login shop_member is ready"

# MySQL: the root password is read inside the container.
docker exec -i tb-demo-mysql sh -c \
  'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" exec mysql --protocol=socket -uroot' <<SQL
CREATE USER IF NOT EXISTS 'support_member'@'%' IDENTIFIED BY '$support_pw';
ALTER USER 'support_member'@'%' IDENTIFIED BY '$support_pw';
GRANT SELECT ON support.* TO 'support_member'@'%';
SQL
echo "tb-demo-mysql: login support_member is ready"
