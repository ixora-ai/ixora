# Baseline thresholds

Recommended values for security system values, keyed by the
`QSYS2.SECURITY_INFO` column that carries each. Treat them as a common
hardening baseline; when the user names a benchmark (CIS IBM i, NIST SP
800-53), that benchmark's value wins, and `query_web` can confirm it.

| System value | SECURITY_INFO column | Recommended | Risk otherwise |
|---|---|---|---|
| QSECURITY | `SECURITY_LEVEL` | 40 or 50 | 30 or lower: no object integrity protection |
| QPWDLVL | `PASSWORD_LEVEL` | 3 | 0 or 1: passwords of at most 10 characters; 2 keeps the old password hashes |
| QCRTAUT | `CREATE_PUBLIC_AUTHORITY` | *USE or *EXCLUDE | *CHANGE (shipped): *PUBLIC can change new objects in libraries with CRTAUT(*SYSVAL) |
| QAUDCTL | `AUDITING_CONTROL` | *AUDLVL and *OBJAUD | *NONE: nothing is audited |
| QAUDLVL | `AUDITING_LEVEL` | At least *AUTFAIL *CREATE *DELETE *SECURITY *SAVRST; add *PGMADP and *OBJMGT to see adopted-authority use and renames | Each missing value is a blind spot |
| QMAXSIGN | `MAXIMUM_SIGNON_ATTEMPTS` | 3 to 5 | *NOMAX: unlimited password guessing |
| QMAXSGNACN | `MAXIMUM_SIGNON_ACTION` | 3 (disable the profile and the device) | 1: only the device is disabled, so guessing continues from another device or over the network |
| QINACTITV | `INACTIVE_JOB_TIMEOUT` | 15 to 60 minutes | *NONE: idle sessions never time out |
| QLMTSECOFR | `LIMIT_SECOFR_ACCESS` | 1 | 0: *ALLOBJ and *SERVICE users can sign on at any device |
| QLMTDEVSSN | (SYSTEM_VALUE_INFO) | 1 | 0: unlimited concurrent device sessions per user |
| QALWOBJRST | `ALLOW_OBJECT_RESTORE` | *NONE outside upgrade and PTF windows | *ALL: restores of system-state and adopting programs are allowed |
| QVFYOBJRST | `VERIFY_OBJECT_RESTORE` | 3 or higher | 1: restored objects are not signature-checked |
| QUSEADPAUT | `USE_ADOPTED_AUTHORITY` | An authorization list | *NONE: any user can create programs that use adopted authority from their callers |

Changing QCRTAUT from *CHANGE can stop users signing on at devices that are
created automatically in QSYS; say so when recommending it.
