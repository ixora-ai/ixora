---
name: schema-exploration
description: >
  Procedure for exploring unfamiliar database schemas on IBM i. Load when the
  user asks to explore a library or schema, wants to know what tables exist,
  needs to understand a table's structure, or wants to preview data.
---

# Schema Exploration Procedure

Systematic approach to exploring an unfamiliar IBM i database schema (library).
Uses built-in MCP server tools for read-only discovery before escalating to
ad-hoc SQL only when necessary.

## Quick Dispatch

| Question | Tool | Source |
|----------|------|--------|
| What tables/views exist in a schema? | `list_tables_in_schema` | MCP server |
| What columns does a table have? | `describe_sql_object` | MCP server |
| How big is a table? When was it last used? | `get_table_statistics` | MCP server |
| What does the data look like? | `sample_rows` | MCP server |
| What objects are in a library (programs, files, etc.)? | `object_statistics` | database_investigation |
| Find unused objects in a library | `find_unused_objects` | database_investigation |

## Procedure

### Step 1: List what exists

Call `list_tables_in_schema` with the schema name. This returns all tables and
views in the schema with row counts.

Review the results to understand the scope:
- How many tables/views are there?
- Do the names suggest a domain (e.g., CUSTMAST, ORDHDR, INVDTL)?
- Are there views that might provide pre-joined or filtered perspectives?

If the user asked about a library (not just database objects), also call
`object_statistics` to see programs, service programs, data areas, and other
object types alongside files.

### Step 2: Assess size and activity

Call `get_table_statistics` for tables of interest. This returns comprehensive
stats: row count, physical size, last used timestamp, and days used.

Use this to prioritize exploration:
- Large, frequently used tables are likely core business data
- Tables not used recently may be historical or obsolete
- Very small tables may be configuration or code tables

### Step 3: Understand structure

Call `describe_sql_object` for the key tables identified in Steps 1-2. This
returns column names, data types, lengths, nullability, and descriptions.

Look for:
- Primary key columns (often first column, or columns with KEY in the name)
- Foreign key relationships (columns matching PK names in other tables)
- Column descriptions (COLHDG/TEXT) that explain the business meaning
- Data types that indicate EBCDIC considerations (CHAR, VARCHAR)

### Step 4: Preview data

Call `sample_rows` for tables where the structure alone doesn't tell the full
story. This generates a sample query to preview actual data values.

Use sample data to understand:
- What actual values look like (codes, descriptions, dates)
- Data quality (nulls, blanks, special values)
- Relationships between tables (matching key values)

### Step 5: Escalate to SQL if needed

If the built-in tools cannot answer the user's question, escalate to ad-hoc
SQL following the SQL Execution Protocol:

1. Explain why ad-hoc SQL is needed
2. Use `describe_sql_object` to verify column names (never guess)
3. Call `validate_query` to check syntax
4. Present the SQL to the user
5. Execute with `execute_sql` (requires confirmation)

Common reasons to escalate:
- JOIN queries across multiple tables
- Aggregations or GROUP BY analysis
- Complex filtering not supported by built-in tools
- Data quality analysis (COUNT DISTINCT, NULL percentages)

## Critical Gotchas

- `list_tables_in_schema` shows database objects (tables, views). For
  non-database objects (programs, commands, data areas), use
  `object_statistics` instead.
- IBM i schemas are libraries. The terms are interchangeable:
  schema = library, table = physical file, view = logical file.
- Column names on IBM i are often short (10 char max for DDS-defined files).
  The column description (TEXT/COLHDG) usually has the human-readable name.
- EBCDIC sort order differs from ASCII. If the user expects case-insensitive
  results, use `UPPER()` in any ad-hoc SQL.
- Some schemas may contain thousands of objects. If `list_tables_in_schema`
  returns a very large result set, ask the user to narrow down by name
  pattern or object type.
