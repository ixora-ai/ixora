# System Security Baseline Thresholds

## `introspect_security` Categories

| Category | What It Checks |
|----------|---------------|
| `security_level` | QSECURITY, QCRTAUT, QPWDLVL, QLMTDEVSSN, QLMTSECOFR, QINACTITV, QMAXSIGN |
| `password` | All QPWD* system values (password rules, expiration, etc.) |
| `audit` | QAUDCTL, QAUDLVL, QAUDLVL2, QAUDENDACN, QAUDFRCLVL, QCRTOBJAUD |
| `authority` | Count of users with each special authority |
| `wrapped_procedures` | SQL PL procedures with obfuscated source |
| `all` | All of the above |

**When to use each category:**
- Quick posture check: `security_level`
- Password policy audit: `password`
- Audit readiness: `audit`
- Privilege distribution: `authority`
- Full baseline: `all`

## Key Baselines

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
