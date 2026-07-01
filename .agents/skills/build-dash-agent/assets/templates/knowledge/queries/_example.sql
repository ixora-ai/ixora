-- <query example_metric_name>
-- <description>One-sentence summary — appears in knowledge search results.</description>
-- <parameters>
--   year: YEAR to report on (default <default>)
--   limit: FETCH FIRST N rows (default 10)
-- </parameters>
-- <notes>
--   Why this is the canonical shape. Which filter enforces "completed".
--   Why the join order matters (e.g. filter fact by pre-extracted YEAR
--   before joining the dim).
-- </notes>
-- <query>
SELECT
    -- Name aliases: snake_case so callers can pipe to pandas/CSV without
    -- TRIMing CHAR headings.
    TRIM(d.GROUP_COL)                    AS group_col,
    SUM(f.CANONICAL_METRIC)              AS metric_value,
    COUNT(*)                             AS row_count
FROM LIBRARY.FACT_TABLE f
JOIN LIBRARY.DIM_TABLE  d
  ON d.PK = f.FK
WHERE f.YEAR = <default_year>
  AND f.COMPLETED_FLAG IN ('N', 'A')
  AND f.STATUS = 'F'
GROUP BY d.GROUP_COL
ORDER BY metric_value DESC
FETCH FIRST 10 ROWS ONLY
-- </query>
