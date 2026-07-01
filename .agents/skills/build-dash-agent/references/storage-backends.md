# Storage backends: `ibmi` vs `postgres`

`DashDomainConfig.storage_backend` controls where the Engineer materializes derived assets. Default is `"ibmi"` — set `"postgres"` for the Agno-dash-style separation of source and derived.

## `storage_backend="ibmi"` (default)

| Role | Read | Write |
|---|---|---|
| Analyst | IBM i libraries in `read_libraries` + the lab library | — |
| Engineer | Same | IBM i library = `write_library` via MCP `execute_sql` |

The lab library is a regular IBM i library (all caps, `[A-Z][A-Z0-9_]*`). The Engineer keeps CL/PASE command tools if `enable_system_actions=True` for housekeeping (CRTLIB, CHGOBJOWN).

**Pick when:**
- Derived assets must live on IBM i (downstream consumers use QSYS2 / 5250 / native SQL).
- The lab is already a real IBM i library someone else depends on.

**Write-library naming:** must be a valid IBM i library name, e.g. `TOYLAB`, `EMPLAB`.

## `storage_backend="postgres"`

| Role | Read | Write |
|---|---|---|
| Analyst | IBM i libraries in `read_libraries` (MCP) + Postgres schema = `write_library` via `SQLTools` | — |
| Engineer | IBM i libraries in `read_libraries` (MCP, read-only) | Postgres schema = `write_library` via `SQLTools.run_sql_query` (confirmation-gated) |

`SQLTools` binds to `db.engine.get_engine()` — the shared SQLAlchemy engine — so there's no connection-pool fragmentation. The Analyst gets the same `SQLTools` (no confirmation gate) and is instruction-bound read-only.

**Pick when:**
- You want analytics outputs isolated from the IBM i production surface.
- Mirrors the official Agno dash pattern: source stays read-only, derived goes to a local analytics store.
- `enable_system_actions` is meaningless — CL/PASE doesn't apply to Postgres and is silently dropped.

**Write-library naming:** must be a valid Postgres identifier, `[a-z_][a-z0-9_]*`. The config validator raises `ValueError` at import time if not. Convention: `dash_<domain_id>`.

## ETL pattern for Postgres

The Engineer cannot do `CREATE TABLE dash_toystore.t_foo AS SELECT * FROM TOYSTORE3.ITEM_FACT` — those are different databases. The pattern is **aggregate-then-ship**:

1. `execute_sql` against IBM i with a SELECT that already aggregates to the target grain (pre-extracted YEAR/MONTH/QUARTER columns make this fast). Return a small result set to the model.
2. `run_sql_query` against Postgres to `CREATE TABLE IF NOT EXISTS dash_<domain>.t_<purpose>` with the right columns.
3. `run_sql_query` to `INSERT INTO dash_<domain>.t_<purpose> VALUES (...)` with the aggregated rows.

Write the Engineer mission to make this explicit — the template's `_ENGINEER_POSTGRES` already does. See `agents/dash/instructions.py`.

## Safety boundaries (Postgres)

The `agentos-db` also holds AgentOS sessions, pgvector knowledge tables, and auth state. **The Engineer is instruction-bound to `dash_<domain>` and must refuse writes to any other schema.** There's no SQL-parser enforcement today — the design doc lists it as a v2 follow-up. Confirmation-gating on `run_sql_query` + explicit instruction constraints is the current guard.

## Schema auto-creation

`SQLTools` does not auto-create the schema. Either:
- Let the Engineer run `CREATE SCHEMA IF NOT EXISTS dash_<domain>;` on its first write (confirmation-gated).
- Pre-create it: `docker compose exec agentos-db psql -U ai -d ai -c "CREATE SCHEMA IF NOT EXISTS dash_<domain>;"`.

Neither is required at team-registration time — the team boots fine with or without the schema; the Engineer just creates it on demand.
