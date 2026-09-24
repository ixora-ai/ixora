# Code review: SQL injection and wrapped routines

SQL runs through `validate_and_run_sql`; replace `ACMEDEV` with the schema
under review.

## Injection surfaces

- **Predicate**: input concatenated into a WHERE clause, for example
  `' OR 1 = QSYS2.QCMDEXC('DLTLIB ACMEDEV') OR '' = '`.
- **Select list or ORDER BY**: input concatenated where a function call is
  legal.
- **Table-driven SQL**: statement text read from a table. Anyone who can
  update the table (`list_db_files_updatable_by_any_user`) controls the
  SQL. Under system naming an unqualified table name resolves to QTEMP
  before the user libraries, so a caller can supply a QTEMP copy.

A routine that accepts an SQL string as a parameter is the same risk by
design. IBM Navigator for i, whose routines live in QNEWNAVSRV, needed
fixes for this class (CVE-2022-22495, CVE-2022-43859).

## Finding candidate routines

SQL routines outside IBM schemas that prepare or execute dynamic SQL:

```sql
SELECT routine_schema, routine_name, routine_type, routine_definer,
       routine_created, external_name
  FROM qsys2.sysroutines
  WHERE routine_body = 'SQL'
    AND routine_schema = 'ACMEDEV'
    AND routine_definition NOT LIKE 'WRAPPED%'
    AND (UPPER(routine_definition) LIKE '%EXECUTE IMMEDIATE%'
         OR UPPER(routine_definition) LIKE '%PREPARE %')
```

Read a candidate's body with `describe("ACMEDEV.ORDER_SEARCH", "PROCEDURE")`
(or `"FUNCTION"`). The pattern to flag is a statement string built with
`CONCAT` or `||` from a parameter and then prepared or executed. Parameter
markers (`?` with `USING`) are safe. Embedded SQL in RPG, COBOL or C
programs shows as `SQL_STATEMENT_COUNT > 0` in `QSYS2.PROGRAM_INFO`, but
its source is not in the catalog; say that it needs a source review.

## Rating

Rate by whose authority the injected SQL runs with. `EXTERNAL_NAME`
(`LIB/OBJECT`, plus the entry point in parentheses for a function) names
the routine's program in `QSYS2.PROGRAM_INFO`:

- Runs as the owner (`SQL_DYNAMIC_USER_PROFILE = '*OWNER'`): CRITICAL when
  the owner has *ALLOBJ, because any caller runs CL as that owner through
  QCMDEXC; HIGH otherwise.
- Runs as the caller: HIGH if the routine serves remote users through a
  shared service profile, otherwise MEDIUM (callers gain only what they
  already had, through a path nobody audits).

## Wrapped routines

Wrapped routines (created with `SYSIBMADM.WRAP` or
`SYSIBMADM.CREATE_WRAPPED`) have a definition that starts with `WRAPPED`,
so their logic cannot be read:

```sql
SELECT routine_schema, routine_name, routine_type, routine_definer,
       routine_created, external_name
  FROM qsys2.sysroutines
  WHERE routine_definition LIKE 'WRAPPED%'
    AND (routine_schema NOT LIKE 'Q%' OR routine_schema IN ('QGPL', 'QUSRSYS'))
    AND routine_schema NOT LIKE 'SYS%'
  ORDER BY routine_created DESC
```

Wrapping is a normal way to protect vendor code, so a wrapped routine is
MEDIUM on its own. Raise it when the routine's program adopts its owner's
authority, the definer is unknown, or it appeared recently. The body cannot
be reviewed, so the next step is asking the vendor or owner what it does.
