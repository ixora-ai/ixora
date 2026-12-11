#!/bin/sh
# Runs once, on the first start of an empty data volume (docker-entrypoint-initdb.d).
# Creates the owner login shop and the read-only login shop_ro with the
# passwords from SHOP_PASSWORD and SHOP_RO_PASSWORD (compose passes them in).
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v shop_pw="$SHOP_PASSWORD" -v ro_pw="$SHOP_RO_PASSWORD" <<'SQL'
CREATE ROLE shop LOGIN PASSWORD :'shop_pw';
CREATE ROLE shop_ro LOGIN PASSWORD :'ro_pw';
-- Read access to the statistics views (pg_stat_*, pg_stat_statements) for the
-- Toolbox monitor and health toolsets. pg_monitor grants no write privilege.
GRANT pg_monitor TO shop_ro;
ALTER DATABASE shop OWNER TO shop;
ALTER SCHEMA public OWNER TO shop;
-- list_query_stats reads pg_stat_statements; compose preloads the library.
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
SQL
