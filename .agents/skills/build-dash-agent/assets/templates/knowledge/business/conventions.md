# {{DOMAIN_NAME}} — Business Conventions

## Canonical metrics

- **<metric 1>** → `SUM(<col>)` from `<table>`. <When to use / not use.>
- **<metric 2>** → formula. <Edge cases.>
- **"Completed" filter** → `<exact predicate>`. Reference this from
  everywhere instead of re-stating.

## Time filtering

- Canonical date column: `<column>` on `<table>`. Coverage: `<start>`
  through `<end>`. Only `<year>` is complete.
- Pre-extracted helpers (`YEAR`, `MONTH`, `QUARTER`) — prefer these
  over casting from raw DATE on large fact tables.
- Warn about partial-year comparisons in the narrative.

## String-column gotchas

- `<col1>`, `<col2>` are fixed-width `CHAR`. **Trim before grouping**
  or the same logical value appears twice.
- `<encoded col>` packs meaning (e.g. `'Brand#13'` = Manufacturer#1,
  brand-3) — decompose before aggregating.

## Fact table variants

`<canonical>` is the canonical fact table. `<variants>` are partition /
history experiments — default to the canonical unless the user names a
variant explicitly. Empty views to ignore: `<...>`.

## Derived {{STORAGE_NOUN}} ({{WRITE_TARGET}})

- All derived objects belong in {{WRITE_TARGET}}. Naming:
  `{{WRITE_TARGET}}.{{PREFIX_VIEW}}_<purpose>` for views,
  `{{WRITE_TARGET}}.{{PREFIX_TABLE}}_<purpose>` for materialized tables.
- Every new object gets explained in the response so the learning
  extractor captures it: object name, source joins, column list with
  types, grain, intended use case.
- <Materialize-vs-view rule of thumb for this domain.>

## Things not to do

- Never write outside {{WRITE_TARGET}}. Source libraries are read-only.
- Never `DROP` a `{{WRITE_TARGET}}.{{PREFIX_TABLE}}_*` table without
  explicit user confirmation.
- Never use `<anti-pattern>` as a proxy for `<correct metric>` — it
  ignores `<context>`.
