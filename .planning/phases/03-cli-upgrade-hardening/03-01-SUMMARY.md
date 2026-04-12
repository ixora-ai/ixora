# Plan 03-01: Compose throwOnError + Env Key Registration — Summary

**Status:** Complete
**Duration:** ~3 min
**Commits:** 3 (in ixora-cli companion repo)

## What Was Built

Added `throwOnError` option to `runCompose()` in `compose.ts` so callers can catch compose failures instead of `process.exit()` terminating the process. Also registered `IXORA_PREVIOUS_VERSION` in `KNOWN_KEYS` in `env.ts` so the key survives `.env` rewrites via `writeEnvFile()`.

## Key Changes

### Task 1: throwOnError for runCompose
- Modified `runCompose()` signature to accept `{ throwOnError?: boolean }` in options
- When `throwOnError: true`, throws an `Error` with exit code and stderr instead of calling `process.exit()`
- When `throwOnError` is absent/false, preserves existing `process.exit()` behavior (backward compatible)
- Added 4 tests covering: throw behavior, process.exit preservation, error message format, default behavior

### Task 2: IXORA_PREVIOUS_VERSION env key
- Added `"IXORA_PREVIOUS_VERSION"` to `KNOWN_KEYS` array in `env.ts`
- Added preservation logic in `writeEnvFile()` to retain `IXORA_PREVIOUS_VERSION=` lines during rewrites

## Self-Check: PASSED

| Criterion | Status |
|-----------|--------|
| compose.ts contains `throwOnError` option | Verified |
| compose.ts preserves process.exit when throwOnError absent | Verified |
| env.ts KNOWN_KEYS contains IXORA_PREVIOUS_VERSION | Verified |
| Tests pass (compose.test.ts) | Verified |

## Key Files

### Created
- `ixora-cli/tests/lib/compose.test.ts` (new test cases)

### Modified
- `ixora-cli/src/lib/compose.ts` — throwOnError option
- `ixora-cli/src/lib/env.ts` — IXORA_PREVIOUS_VERSION in KNOWN_KEYS

## Deviations

None — plan executed as specified.

## Companion Repo Commits

Commits landed in `ixora-cli` (companion repo), not the main ixora repo:
- `4330d47` test(03-01): add failing tests for throwOnError behavior
- `862ab27` feat(03-01): add throwOnError option to runCompose
- `a5dd174` feat(03-01): add IXORA_PREVIOUS_VERSION to KNOWN_KEYS
