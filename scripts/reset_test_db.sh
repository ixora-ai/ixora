#!/usr/bin/env bash
# Drop and recreate the integration-test database.
#
# Reads connection settings from the same env vars used by the app
# (DB_HOST, DB_PORT, DB_USER, DB_PASS) and the test-DB name from
# IXORA_TEST_DB_NAME (default: agentos_test).
#
# Use this when a schema migration introduces drift that the auto-create
# fixture won't fix (it only creates the DB if missing — it doesn't drop
# tables that already exist with stale columns).

set -euo pipefail

DB_HOST="${DB_HOST:-localhost}"
DB_PORT="${DB_PORT:-5432}"
DB_USER="${DB_USER:-ai}"
DB_PASS="${DB_PASS:-ai}"
TEST_DB="${IXORA_TEST_DB_NAME:-agentos_test}"

echo "Resetting test database: ${TEST_DB} on ${DB_HOST}:${DB_PORT}"

export PGPASSWORD="${DB_PASS}"

# Terminate active connections to the target DB so DROP doesn't block
psql -h "${DB_HOST}" -p "${DB_PORT}" -U "${DB_USER}" -d postgres -v ON_ERROR_STOP=1 <<SQL
SELECT pg_terminate_backend(pid)
FROM pg_stat_activity
WHERE datname = '${TEST_DB}' AND pid <> pg_backend_pid();
DROP DATABASE IF EXISTS "${TEST_DB}";
CREATE DATABASE "${TEST_DB}";
SQL

# Recreate the pgvector extension
psql -h "${DB_HOST}" -p "${DB_PORT}" -U "${DB_USER}" -d "${TEST_DB}" -v ON_ERROR_STOP=1 \
	-c "CREATE EXTENSION IF NOT EXISTS vector;"

# Drop the per-worker databases of a parallel run (agentos_test_gw0, ...).
# The next run creates them again.
psql -h "${DB_HOST}" -p "${DB_PORT}" -U "${DB_USER}" -d postgres -v ON_ERROR_STOP=1 -At \
	-c "SELECT datname FROM pg_database WHERE datname ~ '^${TEST_DB}_gw[0-9]+\$'" |
	while read -r worker_db; do
		psql -h "${DB_HOST}" -p "${DB_PORT}" -U "${DB_USER}" -d postgres -v ON_ERROR_STOP=1 \
			-c "DROP DATABASE IF EXISTS \"${worker_db}\" WITH (FORCE);"
	done

echo "Test database ${TEST_DB} reset complete."
