# SQL PL Obfuscation Analysis

Procedures for investigating wrapped (obfuscated) SQL PL procedures.

## Investigation Procedure

1. Use `introspect_security(category='wrapped_procedures')` to find wrapped procedures
2. Wrapped code (via SYSIBMADM.WRAP or SYSIBMADM.CREATE_WRAPPED) is unreadable —
   it can hide malicious logic
3. Flag any wrapped procedures in non-IBM libraries (user libraries)
4. Cross-reference with adopted authority: a wrapped procedure with USRPRF(*OWNER)
   is particularly dangerous since the logic is hidden
5. Check who created the procedure and when

## What to Watch For

- Wrapping is legitimate for IP protection — not all wrapped procedures are malicious
- Focus on wrapped procedures in non-system libraries
- A wrapped procedure + adopted authority + recent creation = investigate
- Severity: MEDIUM (requires further investigation to confirm risk)
