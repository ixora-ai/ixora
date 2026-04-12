# Phase 3: CLI Upgrade Hardening - Context

**Gathered:** 2026-04-11
**Status:** Ready for planning

<domain>
## Phase Boundary

The ixora CLI upgrade command is resilient to partial failures. Images are pulled before config is written, failures trigger automatic rollback, and post-upgrade health checks confirm the system is operational. The previous version is persisted for rollback support.

</domain>

<decisions>
## Implementation Decisions

### Upgrade flow ordering
- **D-01:** Pull images BEFORE writing the new version to .env. If any pull fails, .env is never modified — the previous version remains intact.
- **D-02:** Upgrade inherently involves a restart. No need to keep old services running during image pulls or minimize downtime. Stop-pull-switch-start is acceptable.
- **D-03:** Save current `IXORA_VERSION` as `IXORA_PREVIOUS_VERSION` in .env before starting the upgrade, enabling rollback.

### Rollback behavior
- **D-04:** Rollback is automatic on any error during upgrade — revert .env to the previous version. No separate `ixora rollback` command needed.
- **D-05:** Rollback scope is .env only. If pulls fail, .env was never modified (D-01). If health check fails after restart, revert `IXORA_VERSION` to `IXORA_PREVIOUS_VERSION`.

### Health validation
- **D-06:** Keep the current health check implementation as-is — API container state inspection with 30-second timeout. No expansion to other services.

### Version tracking
- **D-07:** Single `IXORA_PREVIOUS_VERSION` key in .env alongside `IXORA_VERSION`. One previous version, not a history file.

### Claude's Discretion
- Error message wording and formatting
- Whether to add `IXORA_PREVIOUS_VERSION` to the `KNOWN_KEYS` list in env.ts
- Exact sequencing of compose down/up relative to .env write
- Whether health check failure triggers compose down (stop failed services) or leaves them running for debugging

</decisions>

<canonical_refs>
## Canonical References

**Downstream agents MUST read these before planning or implementing.**

### CLI upgrade implementation
- `ixora-cli/src/commands/upgrade.ts` — Current upgrade command, the primary file to modify
- `ixora-cli/src/lib/env.ts` — .env file read/write utilities (`envGet`, `updateEnvKey`, `writeEnvFile`, `KNOWN_KEYS`)
- `ixora-cli/src/lib/health.ts` — Health check logic (`waitForHealthy`), kept as-is per D-06
- `ixora-cli/src/lib/compose.ts` — Docker/Podman compose runner
- `ixora-cli/src/lib/registry.ts` — GHCR image tag fetching and version normalization

### Legacy CLI (keep in sync)
- `deploy/ixora.sh` — Legacy shell script with parallel `cmd_upgrade()` function (lines ~966-998)

### Requirements
- `.planning/REQUIREMENTS.md` — CLI-01, CLI-02, CLI-03, CLI-04 requirement definitions

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- `envGet(key, envFile)` / `updateEnvKey(key, value, envFile)`: Already handles atomic .env reads and writes — use for `IXORA_PREVIOUS_VERSION`
- `waitForHealthy(composeCmd, timeout)`: Existing health check, no changes needed (D-06)
- `normalizeVersion(version)`: Handles v-prefix normalization
- `runCompose(cmd, args)`: Compose command runner with error propagation

### Established Patterns
- Commands follow the pattern in `upgrade.ts`: detect runtime, validate install, resolve version, execute, report
- .env management uses `updateEnvKey` for in-place updates preserving line ordering
- Error reporting suggests `ixora logs` for debugging

### Integration Points
- `KNOWN_KEYS` array in `env.ts` — may need `IXORA_PREVIOUS_VERSION` added so it survives .env rewrites
- `cmdVersion()` in `version.ts` — could display previous version alongside current
- `docker-compose.yml` template in `multi-compose.ts` — uses `${IXORA_VERSION:-latest}` substitution

</code_context>

<specifics>
## Specific Ideas

- "This phase is about making the CLI easier to use from a user's perspective" — smooth upgrade experience is the priority
- "When we release a new version of ixora the update is smooth"
- "If there's an error during an upgrade, just roll back to the previous version" — simple, automatic, no user intervention needed

</specifics>

<deferred>
## Deferred Ideas

None — discussion stayed within phase scope

</deferred>

---

*Phase: 03-cli-upgrade-hardening*
*Context gathered: 2026-04-11*
