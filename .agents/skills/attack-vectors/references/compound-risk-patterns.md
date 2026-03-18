# Compound Risk Patterns

These combinations are worse together than separately. When you detect a compound
pattern, call it out explicitly as a correlation and escalate the severity rating.

## Identity Takeover Chain

Impersonatable profile (*PUBLIC != *EXCLUDE) + *ALLOBJ or *SECADM special authority
= full system access via `SBMJOB CMD(CHGUSRPRF) USER(target)`.

On IBM i 7.6, check if QIBM_RUN_UNDER_USER_NO_AUTH function usage protects the profile.

## Library List + Trigger Escalation Chain

*PUBLIC *ADD on system library + CHGSYSLIBL not secured -> attacker creates shadow
table in early library -> adds trigger calling CHGUSRPRF -> any UPDATE fires the trigger.

Exploits NAMING(*SYS) with *LIBL resolution.

## Trigger + Adopted Authority Chain

*PUBLIC *OBJALTER on file + file used by adopted-authority program -> trigger program
runs under elevated authority context, enabling privilege escalation without direct
program access.

## Rename + View Substitution Chain

*PUBLIC *OBJMGT on file + *UPDATE on library -> rename legitimate table -> create view
with malicious C function via qsys2.qcmdexc -> any query against the original name
executes commands.

## SQL Injection + Command Execution Chain

Dynamic SQL with user input + qsys2.qcmdexc accessible -> arbitrary CL commands
under program authority. Especially dangerous with DYNUSRPRF=*OWNER.

## Service Account Exposure

Service account with *PUBLIC *USE + password set (not *NOPWD) = automated
exploitation target.
