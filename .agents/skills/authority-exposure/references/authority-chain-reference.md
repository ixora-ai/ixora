# Authority Chain Reference

## IBM i Authority Requirements for Database File Operations

| Operation | Library Authority | File Authority |
|-----------|------------------|----------------|
| Read | *USE | *OBJOPR + *READ |
| Insert | *USE | *OBJOPR + *ADD |
| Delete | *USE | *OBJOPR + *DLT |
| Update | *USE | *OBJOPR + *UPD |

## IBM i 7.6 Function Usage Protection

`CHGFCNUSG FCNID(QIBM_RUN_UNDER_USER_NO_AUTH) USER(profile) USAGE(*DENIED)`

Prevents anyone from swapping to the protected profile's identity via
QSYGETPH/QWTSETP APIs. Recommend for all high-privilege profiles on IBM i 7.5+.

## Profiles Excluded from Impersonation Lockdown

These profiles are excluded from lockdown by default (IBM system profiles):
- QDBSHR
- QDBSHRDO
- QDOC
- QTMPLPD
