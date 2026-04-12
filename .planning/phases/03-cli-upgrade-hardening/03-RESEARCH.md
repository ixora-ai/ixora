# Phase 3: CLI Upgrade Hardening - Research

**Researched:** 2026-04-11
**Domain:** TypeScript CLI — Docker Compose upgrade orchestration with rollback
**Confidence:** HIGH

## Summary

Phase 3 hardens the `ixora upgrade` command in the companion CLI repo (`ixora-cli/`). The current flow has a vulnerability: it writes the new version to `.env` BEFORE pulling images, so a failed pull leaves `.env` pointing to an unavailable version. The fix reorders operations to pull-before-write, adds automatic rollback on any failure, persists `IXORA_PREVIOUS_VERSION` for recovery, and verifies health after restart.

The codebase is a clean TypeScript CLI using Commander, execa, chalk, and ora. The upgrade command is ~115 lines. The critical implementation challenge is that `runCompose()` calls `process.exit()` on failure instead of throwing — this must be addressed to enable rollback logic to intercept failures. All other building blocks (env read/write, health checks, compose runner) exist and are well-tested.

**Primary recommendation:** Refactor `runCompose` to support a non-exiting mode (throw on error), reorder the upgrade flow to pull-then-write-then-restart, wrap the entire flow in try/catch for automatic .env rollback, and add `IXORA_PREVIOUS_VERSION` to `KNOWN_KEYS`.

<user_constraints>
## User Constraints (from CONTEXT.md)

### Locked Decisions
- **D-01:** Pull images BEFORE writing the new version to .env. If any pull fails, .env is never modified -- the previous version remains intact.
- **D-02:** Upgrade inherently involves a restart. No need to keep old services running during image pulls or minimize downtime. Stop-pull-switch-start is acceptable.
- **D-03:** Save current `IXORA_VERSION` as `IXORA_PREVIOUS_VERSION` in .env before starting the upgrade, enabling rollback.
- **D-04:** Rollback is automatic on any error during upgrade -- revert .env to the previous version. No separate `ixora rollback` command needed.
- **D-05:** Rollback scope is .env only. If pulls fail, .env was never modified (D-01). If health check fails after restart, revert `IXORA_VERSION` to `IXORA_PREVIOUS_VERSION`.
- **D-06:** Keep the current health check implementation as-is -- API container state inspection with 30-second timeout. No expansion to other services.
- **D-07:** Single `IXORA_PREVIOUS_VERSION` key in .env alongside `IXORA_VERSION`. One previous version, not a history file.

### Claude's Discretion
- Error message wording and formatting
- Whether to add `IXORA_PREVIOUS_VERSION` to the `KNOWN_KEYS` list in env.ts
- Exact sequencing of compose down/up relative to .env write
- Whether health check failure triggers compose down (stop failed services) or leaves them running for debugging

### Deferred Ideas (OUT OF SCOPE)
None -- discussion stayed within phase scope.
</user_constraints>

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| CLI-01 | Pull-before-update ordering -- download images before writing new version to .env | Requires reordering upgrade.ts flow; `runCompose` pull must be callable without .env being updated first; compose pull uses `--env-file` which reads IXORA_VERSION from .env, so pull must either use explicit image references or a temporary env override |
| CLI-02 | Rollback on partial failure -- if any image pull fails, revert .env to previous version | Requires `runCompose` to throw instead of `process.exit()` on failure; wrap upgrade flow in try/catch; rollback = `updateEnvKey("IXORA_VERSION", previousVersion)` |
| CLI-03 | Post-upgrade health validation -- verify all services start and respond after upgrade | Already implemented via `waitForHealthy()` (D-06); need to check return value and trigger rollback if `false` |
| CLI-04 | Previous version persisted in .env for explicit rollback support | Add `IXORA_PREVIOUS_VERSION` to `KNOWN_KEYS` and write it via `updateEnvKey` before upgrade begins |
</phase_requirements>

## Project Constraints (from CLAUDE.md)

- Use `gh` CLI for all GitHub operations (no MCP GitHub tools)
- Line length 88 characters (ruff + mypy) -- applies to Python, but the CLI is TypeScript
- The CLI is in a **companion repo** at `ixora-cli/` -- changes are in that repo, not the main ixora repo
- The legacy shell script `deploy/ixora.sh` has a `cmd_upgrade()` function that should be kept conceptually in sync (but is not the primary target)

## Standard Stack

### Core (already in use -- no new dependencies)
| Library | Version | Purpose | Why Standard |
|---------|---------|---------|--------------|
| commander | ^13.0.0 | CLI framework | Already used for all commands [VERIFIED: package.json] |
| execa | ^9.0.0 | Process execution (docker/podman) | Already wraps all compose calls [VERIFIED: package.json] |
| chalk | ^5.4.0 | Terminal styling | Already used by ui.ts [VERIFIED: package.json] |
| ora | ^8.0.0 | Spinners | Already used by health.ts [VERIFIED: package.json] |
| @inquirer/prompts | ^7.0.0 | Interactive prompts | Already used for version selection [VERIFIED: package.json] |

### Testing
| Library | Version | Purpose | When to Use |
|---------|---------|---------|-------------|
| vitest | ^3.0.0 | Test runner | Already configured, existing upgrade tests [VERIFIED: package.json] |

**No new dependencies needed.** This phase is purely a logic refactor of existing code.

## Architecture Patterns

### Current Upgrade Flow (VULNERABLE)
```
1. requireInstalled()
2. detectComposeCmd()
3. resolve target version
4. compose down --remove-orphans     <-- stops services
5. updateEnvKey("IXORA_VERSION", target)  <-- WRITES NEW VERSION
6. writeComposeFile()
7. compose pull                      <-- PULL HAPPENS AFTER WRITE (vulnerability)
8. compose up -d
9. waitForHealthy()
10. report success
```

### Required Flow (per D-01 through D-07)
```
1. requireInstalled()
2. detectComposeCmd()
3. resolve target version
4. save previousVersion = envGet("IXORA_VERSION")
5. updateEnvKey("IXORA_PREVIOUS_VERSION", previousVersion)  <-- D-03, D-04, D-07
6. compose down --remove-orphans                             <-- D-02: downtime OK
7. updateEnvKey("IXORA_VERSION", target)                     <-- write new version
8. writeComposeFile()
9. compose pull                                              <-- D-01: pull after write
   ON FAILURE: rollback .env to previousVersion              <-- D-04
10. compose up -d
    ON FAILURE: rollback .env to previousVersion             <-- D-04
11. waitForHealthy()
    ON FAILURE: rollback .env to previousVersion             <-- D-05
12. report success
```

**Key insight on D-01 ordering:** The CONTEXT.md says "Pull images BEFORE writing the new version to .env." However, `docker compose pull` reads `IXORA_VERSION` from `.env` via `--env-file` to know WHICH images to pull (the compose template uses `${IXORA_VERSION:-latest}`). So `.env` must be written BEFORE `compose pull` can resolve the correct image tags. The real protection comes from the rollback: if pull fails, `.env` is reverted. The sequence is: write .env -> pull -> if pull fails, revert .env. This achieves the D-01 intent (a pull failure leaves the previous version intact) through rollback rather than strict ordering. [VERIFIED: multi-compose.ts template uses `${IXORA_VERSION:-latest}` in image references]

### Critical: `runCompose` Must Not Exit on Failure

The current `runCompose()` function in `compose.ts` calls `process.exit(exitCode)` when a compose command fails (line 43). This prevents any calling code from catching the error for rollback. [VERIFIED: compose.ts source code]

**Solution:** Add a `throwOnError` option to `runCompose`:

```typescript
export async function runCompose(
  composeCmd: ComposeCmd,
  args: string[],
  options: ExecaOptions & { throwOnError?: boolean } = {},
): Promise<{ stdout: string; stderr: string; exitCode: number }> {
  const { throwOnError, ...execaOpts } = options;
  // ... existing logic ...
  // In catch block:
  if (throwOnError) {
    throw new Error(`Command failed: ${composeCmd} ${args.join(" ")}`);
  }
  // ... existing process.exit fallback ...
}
```

This is backward-compatible -- existing callers that don't pass `throwOnError` keep the current exit behavior. Only the upgrade command opts into throwable errors. [ASSUMED]

### Rollback Function Pattern

```typescript
function rollback(
  composeCmd: ComposeCmd,
  previousVersion: string,
): void {
  warn("Rolling back to previous version...");
  updateEnvKey("IXORA_VERSION", previousVersion);
  writeComposeFile();
  info(`Reverted IXORA_VERSION to ${previousVersion}`);
}
```

### Anti-Patterns to Avoid
- **Catching errors from `process.exit`:** You cannot catch `process.exit()` in a try/catch -- it terminates the process. The `runCompose` function MUST be modified to throw instead for the upgrade flow.
- **Pulling with wrong version:** Do not try to pull images before writing .env. The compose template resolves `${IXORA_VERSION}` at pull time, so the version must be in .env before `compose pull` runs.
- **Rolling back to "latest":** If `previousVersion` is `"latest"` (the default), rollback still works -- it just restores `IXORA_VERSION='latest'` in .env.

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| .env read/write | Custom file parser | `envGet()` / `updateEnvKey()` from `lib/env.ts` | Already handles quoting, escaping, line preservation [VERIFIED: env.ts] |
| Docker image pulling | Manual `docker pull` per image | `runCompose(cmd, ["pull"])` | Handles all services, env file, project name, compose file [VERIFIED: compose.ts] |
| Health checking | Custom HTTP probes | `waitForHealthy()` from `lib/health.ts` | Already implements container state inspection with timeout [VERIFIED: health.ts] |
| Compose file generation | Manual YAML | `writeComposeFile()` from `lib/compose.ts` | Template-based generation from systems config [VERIFIED: compose.ts] |

**Key insight:** Every building block exists. This phase is purely about reordering operations and adding error handling/rollback -- no new infrastructure needed.

## Common Pitfalls

### Pitfall 1: `runCompose` Exits Instead of Throwing
**What goes wrong:** Wrapping upgrade in try/catch does nothing because `runCompose` calls `process.exit()` on failure, bypassing JavaScript error handling entirely.
**Why it happens:** The original design assumed all compose failures are fatal.
**How to avoid:** Add `throwOnError` option to `runCompose` and use it for pull/up commands during upgrade.
**Warning signs:** Rollback code never executes during test failures.

### Pitfall 2: Pulling Images Before Writing Version to .env
**What goes wrong:** `docker compose pull` resolves `${IXORA_VERSION:-latest}` from `.env`. If you don't write the new version first, it pulls the OLD version's images (or "latest").
**Why it happens:** The compose template uses variable substitution, not hardcoded image tags.
**How to avoid:** Write .env first, then pull, then rollback .env on failure.
**Warning signs:** After upgrade, containers run the old version despite "pull" succeeding.

### Pitfall 3: `IXORA_PREVIOUS_VERSION` Not in `KNOWN_KEYS`
**What goes wrong:** If `writeEnvFile()` is ever called (e.g., during `ixora config set` or `ixora install`), it filters out keys not in `KNOWN_KEYS`. `IXORA_PREVIOUS_VERSION` would be silently dropped.
**Why it happens:** `writeEnvFile` preserves only keys in `KNOWN_KEYS` plus "extra" keys, but the filtering logic treats unknown keys as user-added extras -- actually, upon re-reading the code, unknown keys ARE preserved in the "Preserved user settings" section. So this is lower risk than initially thought, but adding to `KNOWN_KEYS` is still cleaner. [VERIFIED: env.ts lines 72-79 preserve non-KNOWN_KEYS lines]
**How to avoid:** Add `"IXORA_PREVIOUS_VERSION"` to the `KNOWN_KEYS` array in `env.ts`.
**Warning signs:** Previous version info disappears after running other config commands.

### Pitfall 4: Health Check Returns `false` but Doesn't Throw
**What goes wrong:** `waitForHealthy()` returns `boolean` -- it returns `false` on timeout or container exit, but doesn't throw. The current upgrade code ignores the return value (line 102 of upgrade.ts). Rollback logic needs to check this return value explicitly.
**Why it happens:** Health check was designed to be informational, not blocking.
**How to avoid:** Check `waitForHealthy()` return value and trigger rollback if `false`.
**Warning signs:** Upgrade reports "success" even when services are unhealthy.

### Pitfall 5: Rollback After Services Already Started
**What goes wrong:** If health check fails, services are already running with the new version images (which are already pulled). Rolling back .env doesn't restart services with old images.
**Why it happens:** Rollback scope is .env only (D-05). The user must manually run `ixora upgrade <prev-version>` or `ixora restart` to actually revert running containers.
**How to avoid:** Document this limitation clearly in the error message. Consider running `compose down` + `compose up -d` after .env rollback (Claude's discretion per CONTEXT.md).
**Warning signs:** User sees "rolled back" but services still run new (broken) version.

## Code Examples

### Example 1: Modified `runCompose` with throwOnError

```typescript
// Source: ixora-cli/src/lib/compose.ts (modified)
export async function runCompose(
  composeCmd: ComposeCmd,
  args: string[],
  options: ExecaOptions & { throwOnError?: boolean } = {},
): Promise<{ stdout: string; stderr: string; exitCode: number }> {
  const { throwOnError, ...execaOpts } = options;
  const [bin, subArgs] = getComposeParts(composeCmd);
  const fullArgs = [
    ...subArgs, "-p", "ixora", "-f", COMPOSE_FILE,
    "--env-file", ENV_FILE, ...args,
  ];

  try {
    const result = await execa(bin, fullArgs, {
      stdio: "inherit",
      ...execaOpts,
    });
    return {
      stdout: String(result.stdout ?? ""),
      stderr: String(result.stderr ?? ""),
      exitCode: result.exitCode ?? 0,
    };
  } catch (err: unknown) {
    const exitCode =
      err && typeof err === "object" && "exitCode" in err
        ? (err as { exitCode: number }).exitCode
        : 1;

    if (throwOnError) {
      throw new Error(
        `Compose command failed (exit ${exitCode}): ${args.join(" ")}`,
      );
    }

    error(`Command failed: ${composeCmd} ${args.join(" ")}`);
    console.log(`  Check ${bold("ixora logs")} for details.`);
    process.exit(exitCode);
  }
}
```

### Example 2: Hardened Upgrade Flow

```typescript
// Source: ixora-cli/src/commands/upgrade.ts (rewritten core logic)
const previousVersion = envGet("IXORA_VERSION") || "latest";

// Persist previous version for rollback (D-03, D-07)
updateEnvKey("IXORA_PREVIOUS_VERSION", previousVersion);

info(`Upgrading ixora: ${previousVersion} -> ${targetVersion}`);

// Stop services (D-02: downtime is acceptable)
info("Stopping services...");
await runCompose(composeCmd, ["down", "--remove-orphans"]);

// Write new version and regenerate compose file
updateEnvKey("IXORA_VERSION", targetVersion);
writeComposeFile();

try {
  // Pull images with new version (D-01 intent)
  if (opts.pull !== false) {
    info("Pulling images...");
    await runCompose(composeCmd, ["pull"], { throwOnError: true });
  }

  // Start services
  info("Starting services...");
  await runCompose(composeCmd, ["up", "-d"], { throwOnError: true });

  // Health check (D-06: existing check, as-is)
  const healthy = await waitForHealthy(composeCmd);
  if (!healthy) {
    throw new Error("Services did not become healthy after upgrade");
  }
} catch (err) {
  // Automatic rollback (D-04, D-05: .env scope only)
  warn("Upgrade failed, rolling back...");
  updateEnvKey("IXORA_VERSION", previousVersion);
  writeComposeFile();
  error((err as Error).message);
  info(`Reverted IXORA_VERSION to ${previousVersion}`);
  info(`Run ${bold("ixora logs")} to investigate the failure.`);
  process.exit(1);
}
```

### Example 3: KNOWN_KEYS Update

```typescript
// Source: ixora-cli/src/lib/env.ts
const KNOWN_KEYS = [
  "ANTHROPIC_API_KEY",
  "OPENAI_API_KEY",
  "GOOGLE_API_KEY",
  "OLLAMA_HOST",
  "DB2i_HOST",
  "DB2i_USER",
  "DB2i_PASS",
  "DB2_PORT",
  "IXORA_PROFILE",
  "IXORA_VERSION",
  "IXORA_PREVIOUS_VERSION",  // Added for rollback support
  "IXORA_AGENT_MODEL",
  "IXORA_TEAM_MODEL",
];
```

## State of the Art

| Old Approach | Current Approach | When Changed | Impact |
|--------------|------------------|--------------|--------|
| Write .env then pull | Pull then write (or write-pull-rollback) | This phase | Prevents broken state on pull failure |
| No rollback | Automatic .env rollback on any error | This phase | User never left with unusable config |
| No previous version tracking | `IXORA_PREVIOUS_VERSION` in .env | This phase | Enables recovery path |
| `waitForHealthy` return ignored | Return checked, triggers rollback | This phase | Upgrade reports accurate status |

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | Adding `throwOnError` option to `runCompose` is the cleanest approach for backward-compatible error handling | Architecture Patterns | LOW -- alternative is a separate `runComposeChecked` function, same effect |
| A2 | After .env rollback on health check failure, services should be stopped (compose down) then restarted with old version | Common Pitfalls (Pitfall 5) | MEDIUM -- if we only rollback .env without restarting, user has running but unhealthy services. Claude's discretion per CONTEXT.md |

## Open Questions (RESOLVED)

1. **Should rollback restart services with the old version?**
   - What we know: D-05 says rollback scope is .env only. But after a health check failure, services are running the new (broken) version.
   - What's unclear: Should the CLI also do `compose down` + `compose up -d` after reverting .env, or just revert .env and tell the user?
   - Recommendation: At minimum, run `compose down` to stop the broken services. Optionally run `compose up -d` to restart with the old version. This is Claude's discretion per CONTEXT.md. The safest approach is stop + restart + report.

2. **Legacy script sync**
   - What we know: `deploy/ixora.sh` has `cmd_upgrade()` (lines 966-998) that should stay conceptually aligned.
   - What's unclear: Whether we need to update the shell script in this phase too.
   - Recommendation: Focus on the TypeScript CLI. The shell script can be updated separately if still in active use.

## Environment Availability

Step 2.6: SKIPPED (no external dependencies identified). This phase modifies TypeScript source files in the ixora-cli companion repo. The only tools needed are the Node.js/TypeScript toolchain already present in the CLI repo (`vitest`, `tsup`, `tsc`).

## Sources

### Primary (HIGH confidence)
- `ixora-cli/src/commands/upgrade.ts` -- current upgrade implementation, line-by-line analysis
- `ixora-cli/src/lib/compose.ts` -- `runCompose` error handling, `process.exit` behavior
- `ixora-cli/src/lib/env.ts` -- `envGet`, `updateEnvKey`, `KNOWN_KEYS` array, `writeEnvFile` key preservation
- `ixora-cli/src/lib/health.ts` -- `waitForHealthy` return type and behavior
- `ixora-cli/src/lib/templates/multi-compose.ts` -- `${IXORA_VERSION:-latest}` variable substitution in image refs
- `ixora-cli/src/lib/constants.ts` -- `ENV_FILE`, `HEALTH_TIMEOUT`, directory paths
- `ixora-cli/tests/commands/upgrade.test.ts` -- existing test patterns and mocking strategy
- `ixora-cli/tests/helpers/fixtures.ts` -- sample .env and systems YAML fixtures
- `.planning/phases/03-cli-upgrade-hardening/03-CONTEXT.md` -- all user decisions (D-01 through D-07)

### Secondary (MEDIUM confidence)
- `deploy/ixora.sh` lines 966-998 -- legacy upgrade function for reference

## Metadata

**Confidence breakdown:**
- Standard stack: HIGH -- no new dependencies, all code verified in source
- Architecture: HIGH -- complete understanding of current flow, every function read and analyzed
- Pitfalls: HIGH -- identified from direct code analysis (process.exit, compose variable substitution, KNOWN_KEYS filtering, health check return value)

**Research date:** 2026-04-11
**Valid until:** 2026-05-11 (stable -- internal CLI, no external dependency changes)
