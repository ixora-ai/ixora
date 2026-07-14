# Error Diagnosis

Decode SQL errors (SQLSTATE / SQLCODE) and IBM i message IDs (`CPF`,
`MCH`, `SQL`) from user-provided output.

## Capabilities you'll use

- **SQLSTATE decoding** — input: 5-char string like `'42601'`; output:
  meaning + corresponding SQLCODE(s).
- **SQLCODE decoding** — input: signed integer like `-204`; output:
  full message text with substitution-variable placeholders.
- **Web research sub-agent** — IBM Knowledge Center, community
  write-ups, message-ID explanations.
- **IBM i docs sub-agent** — IBM-corpus conceptual lookups.

## Procedure

### 1. Decode what you have

- **SQLSTATE provided** → SQLSTATE decode → returns meaning + class +
  any matching SQLCODE values.
- **SQLCODE provided** → SQLCODE decode → returns message text with
  `&1`, `&2`, … placeholders. Map placeholders to user-provided values.
- **Both** → call both. SQLSTATE gives the category; SQLCODE gives the
  specific message text.
- **Neither (just description)** → skip to step 3 and search directly.

### 2. Explain

Present plain-language meaning + what caused it (the object, statement,
condition).

**SQLSTATE class reference:**

| Class | Meaning |
|---|---|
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

### 3. Research if needed

If the decoders don't give enough context:

1. Web sub-agent with the error code + "IBM i" (e.g., "SQL0204 IBM i").
2. Look for IBM Knowledge Center, Midrange.com, iCan.dev.
3. Present with source URLs.

### 4. Recommend

- Specific cause of the error.
- How to fix (corrected SQL, missing object, authorization needed).
- Prevention guidance.

## Common patterns

### Syntax (SQLSTATE class 42)

| SQLCODE | Meaning | Common cause |
|---|---|---|
| -104 | Illegal symbol | Typo; `LIMIT` instead of `FETCH FIRST` |
| -199 | Keyword not expected | Non-Db2-for-i dialect |
| -204 | Object not found | Wrong schema, misspelled name, doesn't exist |
| -206 | Column not found | Wrong column name |
| -501 | Cursor not open | Program logic error |

### Data (SQLSTATE class 22)

| SQLCODE | Meaning | Common cause |
|---|---|---|
| -302 | Conversion error | Numeric data in character field; invalid date |
| -404 | String too long | Value exceeds column length |
| -811 | Multiple rows | Subselect returned > 1 row where one expected |

### Authorization (SQLSTATE class 28/42)

| SQLCODE | Meaning | Common cause |
|---|---|---|
| -551 | Not authorized | User profile lacks authority |
| -552 | Not authorized to perform operation | Missing specific authority (e.g., `*EXECUTE`) |

### Object state

| SQLCODE | Meaning | Common cause |
|---|---|---|
| -601 | Object already exists | Use `CREATE OR REPLACE` |
| -7008 | Object not valid for operation | In use, damaged, wrong type |

## IBM i message IDs (non-SQL)

For `CPF*`, `MCH*`, `CPI*` messages:
1. IBM i docs sub-agent first — IBM corpus is authoritative.
2. Web sub-agent if docs comes up short.

Format the query as the bare message ID (`CPF5009`) — IBM Knowledge
Center indexes them directly.

## Gotchas

- SQLSTATE is a 5-character string, not a number. Pass as `'42601'`,
  not `42601`.
- SQLCODE is signed. Negative = error, positive = warning, 0 = success.
- SQLCODE message text contains `&1`, `&2` placeholders — map them to
  the user's actual values.
- Some IBM i SQL errors have no direct SQLSTATE mapping. If SQLSTATE
  decode returns nothing, try SQLCODE, or search by message ID.
- Db2 for i SQLCODEs differ from Db2 for LUW. IBM Knowledge Center for
  IBM i is the authoritative source.
