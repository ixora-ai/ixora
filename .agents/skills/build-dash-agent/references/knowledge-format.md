# Knowledge file formats

Three directories live under `agents/dash/examples/<domain>/knowledge/`. The factory renders `tables/` into the agents' instructions at import time; the autoseed thread pushes all three into PgVector on startup.

Contents:
- [`tables/<snake_name>.json`](#tablessnake_namejson)
- [`queries/<label>.sql`](#querieslabelsql)
- [`business/*.md`](#businessmd)
- [What autoseed does with these](#what-autoseed-does-with-these)

## `tables/<snake_name>.json`

One JSON file per table you want the Analyst to know by name. The factory renders all of them into a markdown "SEMANTIC MODEL" block appended to the Analyst and Engineer instructions, so the agents see the schema without having to call `search_knowledge` first.

**Schema:**

```json
{
  "table_name": "LIBRARY.TABLE_NAME",
  "table_description": "One-paragraph purpose. Include row count order-of-magnitude, join keys, and the unit of a row ('one per order line', 'one per day').",
  "table_columns": [
    {
      "name": "COLUMN_NAME",
      "type": "DECIMAL(15,2)",
      "description": "What it means. Flag gotchas inline (pre-extracted from X, fixed-width CHAR — TRIM)."
    }
  ],
  "data_quality_notes": [
    "Bullet points for things that will bite the Analyst later.",
    "Variant tables that look identical but have missing columns.",
    "Columns that superficially work but shouldn't be used (e.g., RETAILPRICE vs REVENUE_WO_TAX)."
  ]
}
```

**Required fields:** `table_name`, `table_description`, `table_columns`.
**Optional:** `data_quality_notes` (list of strings).

**Column entry fields:** `name` (required), `type` (required), `description` (required).

**Write the description to be copy-pasted into a SQL review comment.** Good: "QUANTITY * unit price before DISCOUNT and TAX." Bad: "Extended price field."

## `queries/<label>.sql`

Small validated example queries. Nothing parses the header tags: the loader stores each file as plain text, and the tags keep the label, description, and SQL easy to find in search results. Keep the structure consistent anyway, since the Analyst reads these files verbatim.

**Exact header structure (line-commented SQL):**

```sql
-- <query label_as_identifier>
-- <description>One-sentence summary shown in knowledge search results.</description>
-- <parameters>
--   param_name: meaning (default)
--   another: meaning
-- </parameters>
-- <notes>
--   Why this query is the canonical pattern. What it filters out. Any
--   performance considerations (e.g. "joins 6M fact table first — always
--   filter by YEAR before joining dims").
-- </notes>
-- <query>
SELECT ...
-- </query>
```

**Rules:**

- Keep the SQL under ~25 lines. These are recipes, not dashboards.
- Parameterize the fiddly bits (date range, limit) and explain defaults.
- Always filter to "completed" data in the notes if the domain has returned/open/cancelled rows.
- Prefer the domain's canonical metric columns — refer to `business/conventions.md`.

## `business/*.md`

Free-form markdown. Read verbatim by the Analyst through `search_knowledge`. One file per topic is fine, one file for everything is also fine.

**Minimum sections to include (one per heading):**

```markdown
# <Domain> — Business Conventions

## Canonical metrics
- How to compute the top 3-5 metrics. Use column names. Define the
  "completed" filter exactly once and point here from everywhere else.

## Time filtering
- Which date column is canonical, which are derived, what the coverage
  window is, what to warn about (partial years, future-dated rows).

## String-column gotchas
- Fixed-width CHARs that need TRIM. Encoded values (country codes,
  brand encodings). Compound facet strings.

## Fact table variants
- Which "*_H / *_P / *_v2" tables exist and which one is canonical.
- Empty views to ignore.

## Lab library  (storage_backend='ibmi')
OR
## Derived schema  (storage_backend='postgres')
- Where derived assets live. Naming (T_* / V_* / t_* / v_*). The
  "document what you built" rule so the learning extractor captures
  the object into knowledge.

## Things not to do
- Never write to source libraries / other Postgres schemas.
- Never DROP a T_* without user confirmation.
- Named anti-patterns ("don't use X as a proxy for Y").
```

Write it in the voice of a senior engineer leaving a note for next week's on-call — short, declarative, and specific.

## What autoseed does with these

`agents/dash/autoseed.py` calls `load_knowledge_dir(bundle.knowledge, config.knowledge_path, recreate=False, skip_if_exists=True)`. It inserts every file as one text content row named `<subdir>/<file>` (for example `queries/monthly_revenue.sql`), with the subdirectory as its `category` metadata. Contents rows live in `dash_<domain_id>_contents`, and `skip_if_exists` makes a restart on unchanged files a near no-op. To force a re-embed, change the file or run the re-seed one-liner in the domain's `domain.py` docstring (`recreate=True`).
