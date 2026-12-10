#!/bin/sh
# Runs once, on the first start of an empty data volume, after 01-shop.sql.
# Creates the login shop_member (SELECT on the four shop tables), with the
# password from SHOP_MEMBER_PASSWORD (compose passes it in). A member's own
# personal connection uses it (README, "Connections"). On a volume seeded
# before this file existed, run seed/add_member_logins.sh instead.
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v member_pw="$SHOP_MEMBER_PASSWORD" <<'SQL'
CREATE ROLE shop_member LOGIN PASSWORD :'member_pw';
GRANT USAGE ON SCHEMA public TO shop_member;
GRANT SELECT ON customers, products, orders, order_items TO shop_member;
SQL
