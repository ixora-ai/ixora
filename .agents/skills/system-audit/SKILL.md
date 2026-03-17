---
name: system-audit
description: >
  System security baseline assessment, SQL injection detection, and SQL PL
  obfuscation analysis for IBM i. Load when investigating system configuration
  security (QSECURITY, QAUDCTL, password policy), checking for SQL injection
  vulnerabilities, or reviewing wrapped/obfuscated SQL procedures.
---

# System Audit & Code Inspection

Procedures for assessing system security configuration and detecting
code-level vulnerabilities. These investigations answer: "Is the system
configured securely?" and "Is the application code safe?"

## 1. System Security Baseline

**Tool:** `introspect_security` (returns pre-built SQL recipes)

**Categories:**
- `security_level` — QSECURITY, QCRTAUT, QPWDLVL, QLMTDEVSSN, QLMTSECOFR,
  QINACTITV, QMAXSIGN
- `password` — all QPWD* system values (password rules, expiration, etc.)
- `audit` — QAUDCTL, QAUDLVL, QAUDLVL2, QAUDENDACN, QAUDFRCLVL, QCRTOBJAUD
- `authority` — count of users with each special authority
- `wrapped_procedures` — SQL PL procedures with obfuscated source
- `all` — all of the above

**Investigation procedure:**
1. Call `introspect_security` with the relevant category
2. Execute the returned SQL via `execute_sql` to gather the data
3. Interpret the results against the baseline thresholds below

**Key baselines:**

| System Value | Recommended | Risk if Not |
|---|---|---|
| QSECURITY | 40 or 50 | 30 or below = no integrity protection |
| QCRTAUT | *EXCLUDE | *CHANGE = new objects world-writable by default |
| QPWDLVL | 3 | 0-2 = legacy short passwords only |
| QAUDCTL | *AUDLVL | *NONE = no action auditing |
| QAUDLVL | *AUTFAIL *CREATE *DELETE *SECURITY *SAVRST | Missing entries = blind spots |
| QMAXSIGN | 3-5 | 0 = unlimited sign-on attempts |
| QINACTITV | 15-60 | *NONE = idle sessions never disconnect |
| QLMTSECOFR | 1 | 0 = security officers can sign on anywhere |
| QLMTDEVSSN | 1 | 0 = unlimited concurrent sessions per user |

**When to use each category:**
- Quick posture check: `security_level`
- Password policy audit: `password`
- Audit readiness: `audit`
- Privilege distribution: `authority`
- Full baseline: `all`

## 2. SQL Injection Detection

**Tools:** `execute_sql` with ad-hoc SQL queries (no dedicated MCP tools)

**Three injection surfaces to check:**

1. **Predicate injection** — user input in WHERE clause can embed qsys2.qcmdexc():
   ```sql
   -- Injected: WHERE name = '' OR 1=qsys2.qcmdexc('DLTLIB TOYSTORE') OR ''=''
   ```

2. **Select list injection** — user input in SELECT can call functions:
   ```sql
   -- Injected: SELECT col1, qsys2.qcmdexc('CHGUSRPRF ...') FROM table
   ```

3. **Table-driven SQL** — applications building SQL from database table values
   can be poisoned by modifying the table data

**Investigation procedure:**
1. Use `qsys2.parse_statement()` to analyze suspicious SQL for embedded function calls:
   ```sql
   SELECT * FROM TABLE(qsys2.parse_statement('suspicious SQL statement'))
   ```
2. Check for procedures using dynamic SQL with string concatenation:
   look for PREPARE/EXECUTE patterns with concatenated user input
3. Check for QNEWNAVSRV-style procedures that accept arbitrary SQL input
4. Use `introspect_security(category='wrapped_procedures')` to find obfuscated
   procedures that may hide injected code

**Detection SQL recipe:**
```sql
SELECT * FROM TABLE(qsys2.parse_statement(
  'SELECT col1, qsys2.qcmdexc(''DLTLIB TOYSTORE'') FROM table'))
```
If parse_statement reveals embedded qcmdexc calls, the SQL is an injection vector.

**What to watch for:**
- Any procedure accepting user input and using PREPARE/EXECUTE with concatenation
- Navigator for i (QNEWNAVSRV.NEWNAV) was historically vulnerable to this pattern
- DYNUSRPRF=*OWNER means injected SQL runs under the procedure owner's authority
- Even SELECT statements are dangerous if they embed qsys2.qcmdexc() calls

## 3. SQL PL Obfuscation

**Tool:** `introspect_security` (category='wrapped_procedures')

**Investigation procedure:**
1. Use `introspect_security(category='wrapped_procedures')` to find wrapped procedures
2. Wrapped code (via SYSIBMADM.WRAP or SYSIBMADM.CREATE_WRAPPED) is unreadable —
   it can hide malicious logic
3. Flag any wrapped procedures in non-IBM libraries (user libraries)
4. Cross-reference with adopted authority: a wrapped procedure with USRPRF(*OWNER)
   is particularly dangerous since the logic is hidden
5. Check who created the procedure and when

**What to watch for:**
- Wrapping is legitimate for IP protection — not all wrapped procedures are malicious
- Focus on wrapped procedures in non-system libraries
- A wrapped procedure + adopted authority + recent creation = investigate
- Severity: MEDIUM (requires further investigation to confirm risk)
