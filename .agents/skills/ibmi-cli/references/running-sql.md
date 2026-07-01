# Running SQL — `ibmi sql` and `ibmi validate`

## `ibmi sql` — execute a query

```
ibmi sql [options] [statement]
```

Flags:
- `--file <path>` — read SQL from a file instead of the positional arg.
- `--limit <n>` — cap rows returned.
- `--read-only` — enforce read-only (default: **on**).
- `--no-read-only` — allow INSERT / UPDATE / DELETE / DDL.
- `--dry-run` — echo the resolved SQL without executing.

### Basic queries

```bash
# Inline statement
ibmi --format markdown sql "SELECT * FROM TOYSTORE.PRODUCT FETCH FIRST 5 ROWS ONLY"

# From a file
ibmi --format markdown sql --file ./queries/top_customers.sql

# Cap rows at the CLI layer (independent of any FETCH FIRST in the SQL)
ibmi --format markdown sql --limit 10 "SELECT * FROM TOYSTORE.PRODUCT"
```

### Mutations (opt-in)

`ibmi sql` runs in read-only mode by default. To execute DML/DDL, pass `--no-read-only`. This is in addition to any per-system lock — if the system profile was created with `ibmi system add --read-only`, the system-level block still applies regardless of CLI flags.

```bash
ibmi sql --no-read-only "INSERT INTO TOYSTORE.AUDIT (NOTE) VALUES ('test')"
ibmi sql --no-read-only --file ./migrations/001_add_column.sql
```

### Dry run

`--dry-run` is handy for sanity-checking file-driven SQL before execution. It prints back the exact statement that would be sent.

```bash
ibmi sql --dry-run --file ./migrations/001_add_column.sql
# {"ok":true,"message":"ALTER TABLE ..."}
```

### Streaming and watch

Both are global flags:

- `ibmi --stream sql "SELECT ..."` emits NDJSON (one JSON object per row) — useful for piping into `jq` or another process before the full result set lands.
- `ibmi --watch 30 sql "SELECT COUNT(*) FROM ..."` re-runs the command every 30 seconds. Combine with `--format markdown` for a live dashboard in a terminal.

### Output capture

Pipe and redirect:

```bash
# Markdown to a file
ibmi --format markdown sql "SELECT ..." > result.md

# JSON straight into jq
ibmi --raw sql "SELECT ..." | jq '.data[] | .COLUMN_NAME'

# Or use --output to write directly
ibmi --format csv --output result.csv sql "SELECT ..."
```

Remember: when stdout is not a TTY the default format is JSON. Pass `--format markdown` (or `--format table`, `--format csv`) explicitly if that's what you want captured.

## `ibmi validate <sql>` — parse + existence check

```
ibmi validate <sql>
```

Validates syntax and verifies that every referenced schema/table/column/function exists on the target system. Takes the SQL as a single quoted positional argument — no `--file` variant.

```bash
ibmi validate "SELECT C.NAME, SUM(S.TOTAL) FROM TOYSTORE.CUSTOMER C JOIN TOYSTORE.SALES S ON C.ID = S.CUSTOMER_ID GROUP BY C.NAME"
```

Use this before running a long query, or to sanity-check a generated statement without paying execution cost. Output includes per-reference status (found/not-found) so typos in library or column names surface before you run.
