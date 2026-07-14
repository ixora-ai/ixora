# Schema exploration — schemas, tables, columns, related, describe

The typical exploration flow goes top-down: schema list → table list → column detail → DDL. `related` and `describe` fill in dependency and definition context.

## `ibmi schemas` — list libraries

```
ibmi schemas [--filter <pattern>] [--system-schemas] [--limit <n>] [--offset <n>]
```

- `--filter <pattern>` — SQL LIKE pattern against `SCHEMA_NAME` (e.g. `'MY%'`, `'%TEST%'`).
- `--system-schemas` — include `Q*` and `SYS*` schemas. Off by default, so `--filter 'Q%'` returns nothing without this flag.
- `--limit <n>` — default `50`.
- `--offset <n>` — default `0`, for paging.

Columns returned: `SCHEMA_NAME`, `SCHEMA_TEXT`, `SYSTEM_SCHEMA_NAME`, `SCHEMA_SIZE`.

Examples:

```bash
# All user libraries starting with TOY
ibmi --format markdown schemas --filter 'TOY%'

# Paginate through everything
ibmi --format markdown schemas --limit 100 --offset 0
ibmi --format markdown schemas --limit 100 --offset 100

# Include Q* system schemas
ibmi --format markdown schemas --system-schemas --filter 'QSYS%'
```

## `ibmi tables <schema>` — list tables, views, physical files

```
ibmi tables <schema> [--filter <pattern>] [--limit <n>] [--offset <n>]
```

`<schema>` is positional and required. `--filter` is a SQL LIKE pattern against the table name.

Examples:

```bash
# Everything in TOYSTORE
ibmi --format markdown tables TOYSTORE

# Just tables starting with CUST
ibmi --format markdown tables TOYSTORE --filter 'CUST%'

# Page 2 of 50
ibmi --format markdown tables BIGLIB --limit 50 --offset 50
```

## `ibmi columns <schema> <table>` — column metadata

```
ibmi columns <schema> <table>
```

Two positional args; no filter or pagination flags. Returns one row per column with type, length, precision, nullability, and column text.

```bash
ibmi --format markdown columns TOYSTORE PRODUCT
```

## `ibmi related <library> <object>` — find dependents

```
ibmi related <library> <object> [--type <type>]
```

Surfaces objects that depend on a given database file — indexes, views, triggers, foreign-key constraints, etc.

- `--type <type>` — filter by object type. Common values: `INDEX`, `VIEW`, `TRIGGER`, `FOREIGN KEY`.

```bash
# All objects referencing TOYSTORE.PRODUCT
ibmi --format markdown related TOYSTORE PRODUCT

# Only indexes
ibmi --format markdown related TOYSTORE PRODUCT --type INDEX

# Only foreign-key dependents
ibmi --format markdown related TOYSTORE PRODUCT --type 'FOREIGN KEY'
```

## `ibmi describe <objects>` — generate DDL

```
ibmi describe <objects> [--type <type>]
```

`<objects>` is a comma-separated list of `LIBRARY.OBJECT` tokens in a single positional argument.

`--type` selects the SQL object class. Default is `TABLE`. Accepted values:
`ALIAS, CONSTRAINT, FUNCTION, INDEX, MASK, PERMISSION, PROCEDURE, SCHEMA, SEQUENCE, TABLE, TRIGGER, TYPE, VARIABLE, VIEW, XSR`.

```bash
# Single table DDL
ibmi describe TOYSTORE.PRODUCT --type TABLE

# Multiple tables in one shot
ibmi describe TOYSTORE.PRODUCT,TOYSTORE.INVENTORY,TOYSTORE.SALES --type TABLE

# A stored procedure
ibmi describe TOYSTORE.CALCULATE_TOTAL --type PROCEDURE

# A view
ibmi describe TOYSTORE.PRODUCT_SUMMARY --type VIEW

# All indexes on a library (combine with related for discovery first)
ibmi describe TOYSTORE.IX_PROD_NAME --type INDEX
```

DDL output is raw SQL text — `--format` does not reshape it.

## End-to-end library walkthrough

```bash
# What's there
ibmi --format markdown schemas --filter 'TOY%'

# Full inventory
ibmi --format markdown tables TOYSTORE --limit 200

# For each interesting table: columns + sample rows
ibmi --format markdown columns TOYSTORE PRODUCT
ibmi --format markdown sql "SELECT * FROM TOYSTORE.PRODUCT FETCH FIRST 5 ROWS ONLY"

# Understand relationships before writing queries
ibmi --format markdown related TOYSTORE PRODUCT

# Pull full DDL when the column list isn't enough
ibmi describe TOYSTORE.PRODUCT --type TABLE
```
