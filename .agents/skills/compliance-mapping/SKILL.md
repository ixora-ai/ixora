---
name: compliance-mapping
description: >
  Map IBM i security findings to compliance framework controls: CIS IBM i
  Benchmark, NIST SP 800-53 Rev. 5, and PCI DSS v4.0. Use when producing
  compliance reports, mapping findings to specific controls, or verifying
  coverage against a regulatory framework.
---

# Compliance Mapping

Map every security finding to the relevant compliance controls. Use this skill
when writing the compliance section of a security assessment report.

## CIS IBM i Benchmark v1.0

### Section 1: Initial Setup
- 1.1 — OS Version Currency
- 1.2 — PTF Group Currency

### Section 2: System Values
- 2.1 — QSECURITY Level
- 2.2 — QPWDLVL
- 2.3 — QAUDCTL
- 2.4 — QAUDLVL
- 2.5 — QCRTAUT

### Section 3: Network Configuration
- 3.1 — TELNET Restrictions
- 3.2 — FTP Restrictions
- 3.3 — DDM/DRDA Restrictions

### Section 4: User Management
- 4.1 — User Profile Configuration
- 4.2 — Password Policy
- 4.3 — Group Profile Design
- 4.4 — Special Authority Distribution

### Section 5: Object Security
- 5.1 — Adopted Authority Programs
- 5.2 — Object Authority
- 5.3 — Library List Security
- 5.4 — Command Security

## NIST SP 800-53 Rev. 5

### Relevant Control Families
- **AC** — Access Control
- **AU** — Audit and Accountability
- **CM** — Configuration Management
- **IA** — Identification and Authentication
- **SC** — System and Communications Protection
- **SI** — System and Information Integrity

### Key Controls
- AC-2 — Account Management
- AC-3 — Access Enforcement
- AC-6 — Least Privilege
- AC-6(1) — Authorize Access to Security Functions
- AU-2 — Event Logging
- AU-3 — Content of Audit Records
- CM-5 — Access Restrictions for Change
- CM-6 — Configuration Settings
- IA-2 — Identification and Authentication
- IA-5 — Authenticator Management

## PCI DSS v4.0

### Relevant Requirements
- 2.2 — System components are configured and managed securely
- 5.2 — Malicious software is prevented or detected and addressed
- 6.4 — Public-facing web applications are protected against attacks
- 7.1 — Access to system components and data is limited
- 7.2 — Access to system components and data is appropriately defined and assigned
- 8.1 — Processes and mechanisms for identifying users and authenticating access
- 10.1 — Audit logs are implemented to support detection of anomalies

## Attack Vector to Compliance Mapping

| Vector | CIS IBM i | NIST SP 800-53 | PCI DSS |
|--------|-----------|---------------|---------|
| trigger_attack | 5.1 | AC-6 | 7.1 |
| rename_attack | 5.2 | AC-6 | 7.1 |
| library_list_attack | 5.3 | CM-5 | 6.4 |
| adopted_authority | 5.1 | AC-6(1) | 7.2 |
| impersonation | 4.1 | IA-2 | 8.1 |
| public_read | 5.2 | AC-3 | 7.1 |
| public_write | 5.2 | AC-3 | 7.1 |
| public_delete | 5.2 | AC-3 | 7.1 |
| public_update | 5.2 | AC-3 | 7.1 |
| command_authority | 5.4 | CM-5 | 7.2 |
