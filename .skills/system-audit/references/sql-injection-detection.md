# SQL Injection Detection

Procedures for detecting SQL injection vulnerabilities in IBM i SQL procedures.

## Three Injection Surfaces

### 1. Predicate Injection
User input in WHERE clause can embed qsys2.qcmdexc():
```sql
-- Injected: WHERE name = '' OR 1=qsys2.qcmdexc('DLTLIB TOYSTORE') OR ''=''
```

### 2. Select List Injection
User input in SELECT can call functions:
```sql
-- Injected: SELECT col1, qsys2.qcmdexc('CHGUSRPRF ...') FROM table
```

### 3. Table-Driven SQL
Applications building SQL from database table values can be poisoned by
modifying the table data.

## Investigation Procedure

1. Use `validate_and_run_sql` to call `qsys2.parse_statement()` as a SQL table
   function to analyze suspicious SQL for embedded function calls (see
   `system-audit.sql` for examples). Note: `parse_statement` is a Db2 for i table
   function, not an MCP tool.
2. Check for procedures using dynamic SQL with string concatenation:
   look for PREPARE/EXECUTE patterns with concatenated user input
3. Check for QNEWNAVSRV-style procedures that accept arbitrary SQL input
4. Use `introspect_security(category='wrapped_procedures')` to find obfuscated
   procedures that may hide injected code

## What to Watch For

- Any procedure accepting user input and using PREPARE/EXECUTE with concatenation
- Navigator for i (QNEWNAVSRV.NEWNAV) was historically vulnerable to this pattern
- DYNUSRPRF=*OWNER means injected SQL runs under the procedure owner's authority
- Even SELECT statements are dangerous if they embed qsys2.qcmdexc() calls
