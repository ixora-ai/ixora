# Phase 3: CLI Upgrade Hardening - Discussion Log

> **Audit trail only.** Do not use as input to planning, research, or execution agents.
> Decisions are captured in CONTEXT.md — this log preserves the alternatives considered.

**Date:** 2026-04-11
**Phase:** 03-cli-upgrade-hardening
**Areas discussed:** Upgrade flow & downtime, Rollback scope & triggers, Health validation, Version tracking

---

## Upgrade Flow & Downtime Strategy

| Option | Description | Selected |
|--------|-------------|----------|
| Pull while running | Pull images while old services are still running, minimizing downtime | |
| Stop then pull | Stop services first, pull images, then start new version | ✓ |

**User's choice:** Upgrade inherently involves a restart — no need to minimize downtime
**Notes:** "do not worry about down time upgrade is an inherit restart"

---

## Rollback Scope & Triggers

| Option | Description | Selected |
|--------|-------------|----------|
| Automatic revert on error | If any error during upgrade, automatically revert .env to previous version | ✓ |
| Explicit rollback command | Add `ixora rollback` as a first-class command | |
| Revert + restart old | Roll back .env and also restart the previous version's services | |

**User's choice:** Automatic on any error — "if there's an error during an upgrade, just roll back to the previous version"
**Notes:** Simple automatic rollback, no separate command needed

---

## Health Validation Depth

| Option | Description | Selected |
|--------|-------------|----------|
| Keep as-is | API container check, 30s timeout | ✓ |
| Expand to all services | Check MCP, UI, DB in addition to API | |
| HTTP endpoint checks | Hit actual endpoints, not just container state | |

**User's choice:** Keep current implementation as-is
**Notes:** "Health validation can remain as is"

---

## Version Tracking Format

| Option | Description | Selected |
|--------|-------------|----------|
| IXORA_PREVIOUS_VERSION in .env | Single key alongside IXORA_VERSION | ✓ |
| Version history file | Separate file tracking multiple past versions | |

**User's choice:** Simple single key in .env (implied by overall simplicity preference)
**Notes:** No objection to simplest approach

---

## Claude's Discretion

- Error message wording and formatting
- Whether to add IXORA_PREVIOUS_VERSION to KNOWN_KEYS in env.ts
- Exact sequencing of compose down/up relative to .env write
- Whether health check failure triggers compose down or leaves services for debugging

## Deferred Ideas

None — discussion stayed within phase scope
