---
phase: 03-cli-upgrade-hardening
plan: 02
subsystem: cli-upgrade
tags: [rollback, resilience, health-check, upgrade]
dependency_graph:
  requires: [03-01]
  provides: [hardened-upgrade-flow, rollback-on-failure]
  affects: [ixora-cli/src/commands/upgrade.ts]
tech_stack:
  added: []
  patterns: [try-catch-rollback, throwOnError-compose, health-gate]
key_files:
  modified:
    - ixora-cli/src/commands/upgrade.ts
    - ixora-cli/tests/commands/upgrade.test.ts
decisions:
  - Rollback reverts IXORA_VERSION then regenerates compose file via writeComposeFile
  - Best-effort compose down after rollback to avoid leaving broken containers running
  - IXORA_PREVIOUS_VERSION persisted before compose down so it survives even if down fails
metrics:
  duration: ~3 min
  completed: 2026-04-12T00:31:00Z
  tasks: 2/2
  files_modified: 2
---

# Phase 3 Plan 2: Upgrade Command Rollback -- Summary

Hardened upgrade command with try/catch rollback on pull, up, or health check failure, and IXORA_PREVIOUS_VERSION persistence for recovery.

## What Was Built

Rewrote the upgrade command execution flow to wrap the critical section (image pull, service start, health validation) in a try/catch block. Any failure automatically reverts IXORA_VERSION to the previous value, regenerates the compose file, and stops broken containers. The previous version is persisted as IXORA_PREVIOUS_VERSION in .env before any destructive operation begins.

## Key Changes

### Task 1: Rewrite upgrade command with rollback

- Added `rollback()` helper function that reverts IXORA_VERSION and regenerates compose file
- Added `updateEnvKey("IXORA_PREVIOUS_VERSION", previousVersion)` call before `compose down`
- Changed `runCompose` calls for `pull` and `up` to use `{ throwOnError: true }`
- Changed `waitForHealthy` from fire-and-forget to checked return value (`const healthy = await waitForHealthy(...)`)
- Added try/catch wrapping pull, up, and health check with automatic rollback
- Added best-effort `compose down` in catch block to stop broken containers
- Added `error` import from ui.ts for failure messages

### Task 2: Rollback behavior tests

- Replaced simple `execa` mock with controllable `execaMock` for per-test failure injection
- Added `consoleErrorSpy` to suppress error output during failure tests
- Added `execaMock.mockReset()` in `beforeEach` for clean state per test
- 5 new test cases in "rollback behavior" describe block:
  1. Writes IXORA_PREVIOUS_VERSION before upgrade
  2. Reverts IXORA_VERSION when pull fails
  3. Reverts IXORA_VERSION when compose up fails
  4. Reverts IXORA_VERSION when health check fails
  5. Successful upgrade keeps new version after health check

## Verification

```
Test Files  3 passed (3)
     Tests  44 passed (44)
```

All upgrade, compose, and env tests pass. TypeScript compiles without errors.

## Deviations from Plan

None -- plan executed exactly as written.

## Companion Repo Commits

Commits landed in `ixora-cli` (companion repo), not the main ixora repo:
- `35e3531` feat(03-02): rewrite upgrade command with rollback on failure
- `32464db` test(03-02): add rollback behavior tests for upgrade command

## Self-Check: PASSED

- upgrade.ts: FOUND
- upgrade.test.ts: FOUND
- 03-02-SUMMARY.md: FOUND
- Commit 35e3531: FOUND
- Commit 32464db: FOUND
