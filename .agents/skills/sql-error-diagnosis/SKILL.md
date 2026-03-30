---
name: sql-error-diagnosis
description: >
  Procedure for decoding and resolving SQL errors on IBM i. Load when the user
  reports an SQLSTATE, SQLCODE, SQL error message, or query failure -- including
  syntax errors, object-not-found errors, data conversion errors, and
  authorization failures.
---

# SQL Error Diagnosis Procedure

How to decode SQL errors on IBM i using SQLSTATE and SQLCODE lookup tools, then
research and resolve the underlying cause.

## Quick Dispatch

| User Provides | Tool | What It Returns |
|---------------|------|-----------------|
| SQLSTATE (e.g., '42601') | `sqlstate_info` | Meaning + corresponding SQLCODE(s) |
| SQLCODE (e.g., -204) | `sqlcode_info` | Full message text with substitution variables |
| Error message text only | `web_search_exa` | IBM Knowledge Center docs, community solutions |
| Both SQLSTATE and SQLCODE | `sqlstate_info` then `sqlcode_info` | Complete error context |

## Procedure

### Step 1: Decode the error

Determine what error information the user has provided:

- **SQLSTATE** (5-character string like '42601'): Call `sqlstate_info` with the
  SQLSTATE value. This returns the meaning and any corresponding SQLCODE values.
- **SQLCODE** (negative integer like -204): Call `sqlcode_info` with the SQLCODE
  value. This returns the full message text including substitution variable
  placeholders.
- **Both**: Call both tools. The SQLSTATE gives the category/meaning; the SQLCODE
  gives the specific message text. Together they provide complete context.
- **Neither** (just an error description): Skip to Step 3 and search directly.

### Step 2: Explain the error

Present the decoded error to the user:
- What the error means in plain language
- What caused it (the specific object, statement, or condition)
- The SQLSTATE class meaning (first 2 characters define the category)

**SQLSTATE class reference:**

| Class | Meaning |
|-------|---------|
| 00 | Successful completion |
| 01 | Warning |
| 02 | No data |
| 07 | Dynamic SQL error |
| 08 | Connection exception |
| 21 | Cardinality violation |
| 22 | Data exception (conversion, overflow, truncation) |
| 23 | Constraint violation |
| 24 | Invalid cursor state |
| 26 | Invalid SQL statement identifier |
| 28 | Invalid authorization specification |
| 42 | Syntax error or access rule violation |
| 51 | Invalid application state |
| 56 | Miscellaneous SQL or product error |
| 58 | System error |

### Step 3: Research if needed

If `sqlstate_info` and `sqlcode_info` don't provide enough context to resolve
the issue:

1. Call `web_search_exa` with the error code + "IBM i" (e.g., "SQL0204 IBM i"
   or "SQLSTATE 42704 IBM i")
2. Look for IBM Knowledge Center articles, Midrange.com discussions, or
   iCan.dev blog posts
3. Present findings with source URLs

### Step 4: Recommend a fix

Based on the decoded error and any research, provide:
- The specific cause of the error
- How to fix it (corrected SQL, missing object, authorization needed)
- Prevention guidance for the future

## Common IBM i SQL Error Patterns

### Syntax Errors (SQLSTATE class 42)

| SQLCODE | Meaning | Common Cause |
|---------|---------|-------------|
| -104 | Illegal symbol | Typo, missing comma, wrong keyword (e.g., LIMIT instead of FETCH FIRST) |
| -199 | Keyword not expected | Using keywords not valid in Db2 for i dialect |
| -204 | Object not found | Wrong schema, misspelled name, object doesn't exist |
| -206 | Column not found | Wrong column name -- use `describe_sql_object` to verify |
| -501 | Cursor not open | Program logic error with cursor handling |

### Data Errors (SQLSTATE class 22)

| SQLCODE | Meaning | Common Cause |
|---------|---------|-------------|
| -302 | Conversion error | Numeric data in character field, invalid date format |
| -404 | String too long | INSERT/UPDATE value exceeds column length |
| -811 | Multiple rows | Subselect returned more than one row where one expected |

### Authorization Errors (SQLSTATE class 28/42)

| SQLCODE | Meaning | Common Cause |
|---------|---------|-------------|
| -551 | Not authorized | User profile lacks authority to the object |
| -552 | Not authorized to perform operation | Missing specific authority (e.g., *EXECUTE on a program) |

### Object State Errors

| SQLCODE | Meaning | Common Cause |
|---------|---------|-------------|
| -601 | Object already exists | CREATE when object already present -- use CREATE OR REPLACE |
| -7008 | Object not valid for operation | File in use, damaged, or wrong object type |

## Critical Gotchas

- SQLSTATE is a 5-character string, not a number. Always pass it as a string
  (e.g., `'42601'`, not `42601`).
- SQLCODE is a signed integer. Negative values are errors, positive values are
  warnings, 0 is success.
- `sqlcode_info` returns message text with substitution variables like `&1`,
  `&2`. Map these to the actual values from the user's error output.
- Some IBM i SQL errors have no direct SQLSTATE mapping. If `sqlstate_info`
  returns no results, try `sqlcode_info` with the SQLCODE, or search by
  message ID (e.g., "SQL0204") using `web_search_exa`.
- Db2 for i uses different SQLCODEs than Db2 for LUW (Linux/Unix/Windows) for
  some operations. IBM Knowledge Center for IBM i is the authoritative source,
  not generic Db2 documentation.
