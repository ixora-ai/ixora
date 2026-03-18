---
name: ibmi-security-fundamentals
description: >
  IBM i security domain knowledge: security levels, special authorities,
  *PUBLIC authority types, and core concepts. Load when: (1) reasoning about
  IBM i security mechanics, (2) interpreting authority settings or system values,
  (3) explaining IBM i security behavior to users.
---

# IBM i Security Fundamentals

Core domain knowledge for reasoning about IBM i security findings. This skill
provides the vocabulary and mental model for interpreting all other security skills.

## Key Concepts (brief)

- **QSECURITY levels** — 10 through 50; level 40+ required for production
- **8 special authorities** — *ALLOBJ and *SECADM are CRITICAL risk
- **4 *PUBLIC authority types** — *ALL (CRITICAL) through *EXCLUDE (safe default)
- **Adopted authority** — USRPRF(*OWNER) is the IBM i equivalent of setuid
- **Library list resolution** — search path attack vector when *PUBLIC has *ADD
- **Profile swap** — QSYGETPH/QWTSETP APIs enable impersonation attacks

See `domain-knowledge.md` for full tables (security levels, special authorities,
*PUBLIC types, system values) and detailed concept explanations.

## Reference Documentation

- [Domain Knowledge](./references/domain-knowledge.md) — Complete reference tables and core concept explanations
