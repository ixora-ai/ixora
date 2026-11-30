# Cleanup report: `cleanup/v1-dev-sweep`

Branch `cleanup/v1-dev-sweep` was cut from `v1-dev` at `5beab74`. It holds 22 cleanup commits plus the report commits. Nothing was pushed and no pull request was opened.

`v1-dev` was already checked out in another worktree (`.claude/worktrees/m2-agent-runtime`) and matched `origin/v1-dev`. The branch was therefore created in a new worktree, `.claude/worktrees/cleanup-v1-dev-sweep`, instead of with `git checkout v1-dev` in the main checkout.

## Summary

| Measure | Value |
|---|---|
| Net lines removed | 3,682 (4,156 deleted, 474 added). 3,080 without the two `pnpm-lock.yaml` files |
| Files deleted | 16 (1 added: `tests/yaml/test_domain_tools.py`) |
| Dependencies removed | 7 frontend packages. No Python dependency was removed |
| Duplicates consolidated | 14 |
| Commits | 22, one theme each |

Lines removed by area:

| Area | Files changed | Deleted | Added |
|---|---|---|---|
| Python source, docs, scripts | 35 | 351 | 92 |
| `tests/` | 18 | 1,419 | 299 |
| `carbon-ui/` | 39 | 1,985 | 82 |
| `system-ui/` | 5 | 401 | 1 |

Baseline and final results:

| Gate | Baseline (`5beab74`) | Final |
|---|---|---|
| `ruff format --check .` | pass | pass |
| `ruff check .` | pass | pass |
| `mypy .` | pass, 199 files | pass, 198 files |
| `make manifest-check` | pass | pass |
| `make manifest-schema-check` | pass | pass |
| `make sync-env-check` | pass | pass |
| Unit, HTTP and tools tiers | 3,169 passed | 3,168 passed (one test deleted with the method it covered) |
| Coverage gate (85%) | 94% | 94% |
| YAML tier | 437 passed | 437 passed |
| Integration and registry tiers | 397 passed | 397 passed |
| `tests/test_structured_outputs.py`, `tests/live` | 24 passed, 3 skipped | 24 passed, 3 skipped |
| carbon-ui `pnpm test` | 59 passed | 59 passed |
| carbon-ui `tsc --noEmit`, `pnpm build` | pass | pass |
| system-ui `pnpm lint`, `pnpm typecheck`, `pnpm build` | pass | pass |

The "Final" column is one run of every gate on the clean branch head, after the last cleanup commit. The integration tier ran against a throwaway `agnohq/pgvector:18` container on port 55432, which was removed afterward. The three skipped tests need `ANTHROPIC_API_KEY`, and the live tier skips without `DB2i_*` variables.

Checks that were not run:

- **Running stack.** No stack was started, so no change was driven through the `ixora` CLI.
- **Browser.** The frontend changes passed tests, type checks and builds. Nobody looked at the pages. The points worth a look are listed under "Left for human review".
- **Docker images.** No image was built.
- **CI.** Nothing was pushed, so GitHub Actions did not run.
- **Evals.** `evals/` has no CI coverage. The change there was checked with an import of `evals.harness`, `evals.structural` and `evals.run`.

## How the work was done

1. Baseline: every gate above was run on `5beab74` and recorded.
2. Tools: `vulture`, `deptry`, extra `ruff` rule sets and `knip` produced leads.
3. Analysis: ten Opus subagents each read one area of the repo and returned findings with `git grep` evidence. A second Opus subagent per area tried to refute each proposed change. 139 findings came back.
4. Apply: each change was re-proved with `git grep` before the edit. The Python and test changes were made by hand. One Opus subagent applied the frontend changes, and its diff was reviewed and its gates rerun.
5. Verify: the full Python verification ran on the working tree before each of the two groups of Python and test commits, and once more on the branch head. Each of the 13 Python and test commits was also checked out alone and passed `ruff format --check`, `ruff check`, `mypy` and a full test collection (4,002 tests each). The full test suite did not run per commit. Each carbon-ui commit was type-checked alone, and `4bec7a1` passed the system-ui lint and type check alone.

## Changes made

### Dead code

| Commit | Change | Evidence |
|---|---|---|
| `1cdd6c7` | Deleted `RateLimiter.cleanup` and its one test. | `git grep` for `.cleanup(` found only the test. `check()` already prunes once per window, and `test_check_drops_expired_keys_once_per_window` still covers `_prune`. |
| `6b11170` | Removed re-exports nobody imports through the package: four names in `app/manifest/__init__.py`, six in `skills/__init__.py`, `db_url` in `db/session.py`. | Every `from app.manifest import`, `from skills import` and `db.session` import in live code uses only the names that stay. |
| `b43009d` | Deleted `get_toolset`, `get_toolset_inventory`, `get_toolset_metadata` and `ToolsetCatalog.from_dict` in `agents/utils/tools.py`. | Whole-word `git grep` found only the definitions. |
| `b43009d` | Deleted the `PARALLEL_API_KEY` module constant in `agents/config.py`. | No code reads it. The operator setting `settings.tools.parallel_api_key` is unchanged. |
| `b43009d` | Deleted the `DATA_HANDLING` prompt block in `agents/utils/common.py` and its row in `docs/agents.md`. | The doc row already said "none today". The only importers are in `_archive/`, and those files already fail to import. |
| `b43009d` | Deleted `knowledge/security/context/security_rules.py`, the `RULES_DIR` constant, and the `DESCRIPTION` constants in the two `knowledge_base.py` files. | Nothing imports the module or the constants. `docs/knowledge.md` already said nothing uses `SECURITY_RULES_CONTEXT`. The JSON under `knowledge/rules/` stays and is still loaded. |
| `734c345` | Deleted the `MapepirePool.server` property. | No `.server` access on a pool exists. Every hit is on `ConnectionTarget`. |
| `6999c4f` | carbon-ui: deleted `InlineToolCallCard.tsx`, `lib/audio.ts`, `lib/modelProvider.ts` and `styles/chat-theme.css`. | No import, no dynamic import, no `--chat-` CSS variable use outside the deleted file. |
| `737226e` | carbon-ui: deleted three unused session API functions and five unused route keys. | Whole-word `git grep` found only the definitions. |
| `2d5ec10` | carbon-ui: deleted seven unused exported types, an empty `else if` branch and two identity destructures in the stream hooks. | Each type name appears only at its declaration. |
| `fabc33b` | carbon-ui: deleted `cn`, `truncateText`, `isValidUrl`, and store state that is never read (`endpoints`, `sessionsPageData`, `tracesActiveTraceId`, `selectedSessionIds`). | No reader in the app or tests. The persisted store keys are unchanged. |
| `3ef0d32` | carbon-ui: removed unused imports, the unused `onToggle` prop and three unused handlers in `ChatPage.tsx` (one held a debug `console.log`). | `tsc --noUnusedLocals --noUnusedParameters` reported exactly these names before and nothing after. |
| `47ca9a2` | carbon-ui: deleted 251 lines of CSS rules in `globals.css`. | For each deleted class, `git grep -F` found no use outside CSS, and a search of the Carbon, markdown and syntax-highlighter packages found none of them. |
| `4bec7a1` | system-ui: deleted three unused CSS rules. | The names appear only in `globals.css`. |
| `5b38a14` | system-ui: deleted the unused `useMe` hook. | Only the definition matches. |

### Unused dependencies

| Commit | Change | Evidence |
|---|---|---|
| `99080b6` | carbon-ui: removed `@carbon/ibm-products`, `@ibm/plex`, `dayjs` and `framer-motion`, plus the `sassOptions` block in `next.config.ts` that existed only for `@ibm/plex`. | No import in any file type. The app has no `.scss` files, and the IBM Plex fonts load from the Google Fonts `@import` in `globals.css`. The lockfile diff is removals only. |
| `4bec7a1` | system-ui: removed `@radix-ui/react-dropdown-menu`, `@radix-ui/react-select` and `@radix-ui/react-slot`. | No import. `react-slot` stays in the lockfile as a dependency of `react-dialog`. |

### Duplicated logic

| Commit | Change | Evidence |
|---|---|---|
| `b11a2f6` | `auth/router.py` and `auth/caller.py` now call `auth.decisions.bearer_token` in place of two private copies of the header parse. | The three parses return the same value for every header. HTTP and integration auth tests pass. |
| `b11a2f6` | One `_owned_connections` query in `auth/principals.py`, used by `disable` and by `auth/removal.py`. | The two queries were identical: same columns, filter and order. |
| `c4f33ce` | One `violates_constraint` in `db/engine.py` replaces three identical `_violates` functions. | The three bodies were byte-identical. Integration tests hit the real constraint violations. |
| `8d4f2cf` | One `_require_owner` in `runtime/router.py` replaces three identical five-line blocks. | Same exception, status and message. The similar blocks in `app/` chain the exception differently and were left alone. |
| `5c71eeb` | `IBMiToolkit.validate_and_run_sql` now calls `run_sql`. | The two bodies were identical statement for statement. The tool name, signature and docstring are unchanged, so the tool schema is unchanged. |
| `482b0ec` | One `build_agent` in `evals/cases.py` replaces two private copies. | Identical bodies. |
| `737226e` | carbon-ui: one `createHeaders` in `api/authFetch.ts` replaces three identical copies. | Identical bodies. |
| `2d5ec10` | carbon-ui: removed three duplicate type declarations (`AgentExtraData`, `RunResponseContent`, `Pagination`). | Each duplicate had the same fields as, or a subset of, the type that stays. |
| `fabc33b` | carbon-ui: `formatDateTime` and `formatDuration` in `lib/utils.ts` replace six local copies. | The merged copies give the same output for every string, null or undefined input. `TracesTable` is the one difference: a numeric value would now be read as epoch seconds. Its field is typed as a string and agno sends an ISO date, so the output is the same in practice. Four formatters that differ stay local. |
| `5f038c8` | Tests: one `_os` helper replaces four identical copies in `tests/http`. | Identical bodies. |
| `de6936b` | Tests: `test_mapepire_tls.py` uses `SelfSigned` and `make_self_signed` from `tests/fakes/mapepire_daemon.py` in place of its own copy. | Same key type, subject, validity and file names. |
| `64c467f` | Tests: `tests/yaml/test_domain_tools.py` replaces eleven per-domain files. | The eleven files were identical after replacing their constants. The same 132 test cases run (11 files × 12 assertions), and the tier still reports 437 tests. Test IDs changed from class-based to parametrized. |

### Verbose code

| Commit | Change | Evidence |
|---|---|---|
| `1cdd6c7` | `RateLimiter.check` assigns the pruned list once in place of three statements. | Same list object in both places, inside the same lock. |
| `b11a2f6` | `auth/sa_router.py` uses `functools.cache` in place of a hand-written per-request memo. | The cache is still built per request. |
| `734c345` | `_has_content` is one boolean expression. `_kickoff` returns the awaited call directly. `scripts/sync_env_example.py` lost a redundant branch and a one-line wrapper. | `make sync-env-check` produces the same `example.env`. `mypy` passes. |
| `64c467f` | Removed three unused fixtures in `tests/yaml/conftest.py`. | No test requests them. |

### Leftovers

| Commit | Change |
|---|---|
| `e120e32` | `app/models_router.py` docstring named `restore_wildcard_cors`, which is now `restore_cors`. |
| `e120e32` | `docs/registry.md` said CI fails on a stale `tools/toolsets.json`. CI does not check it. |
| `e120e32` | `Makefile` help called `sync-env-check` a CI gate, which it is not, and left `ruff-format` out of `.PHONY` and the help text. |
| `e120e32` | `scripts/venv_setup.sh` usage line named `dev_setup.sh`. |

## Follow-up after owner review

The owner reviewed the first version of this report and decided three open items. The changes are two more code commits on the same branch. The message of `bf3d2bf` names only the pack change.

| Commit | Decision | Change |
|---|---|---|
| `bf3d2bf` | `system-ui` is no longer needed on v1. | Moved `system-ui/` (32 files) to `_archive/system-ui/`, next to `_archive/agent-ui`. No Dockerfile, compose file or image workflow referenced it. |
| `bf3d2bf` | Runtime-installable packs are not planned. The pack system stays for possible future specialized packs; the default pack is the only one today. | Deleted `register_pack` and `_RUNTIME_PACKS` in `app/packs/__init__.py`. `discover_packs()` now returns `ALL_PACKS`, which holds only `IBMI_CORE`. `TEMPLATE_PACK` and the rest of the pack system are unchanged. |
| `2478bf9` | Follows from the archive. | Removed the `system-ui/` line from `.dockerignore` (`_archive/` is already ignored) and the two `system-ui/**` entries under `paths-ignore` in `.github/workflows/tests.yml`. |

Commit `bf3d2bf` holds both the archive move and the pack change. They were meant to be two commits; a staging mistake put them in one, and history was not rewritten to split them. Reverting `bf3d2bf` undoes both.

Verification after these commits: ruff format, ruff lint, mypy, the three generated-file gates, the unit, HTTP and tools tiers (3,168 passed) and the YAML tier (437 passed). The integration tier and the frontends were not rerun; neither change touches them. The workflow edit is the first change to `.github/workflows/` on this branch, so the next release will rebuild every image instead of re-tagging unchanged ones.

The earlier system-ui commits (`4bec7a1`, `5b38a14`) now apply to the archived copy.

### Multi-instance server removed

The owner then decided to remove `app/multi_main.py`. Commit `3bca119` does it. This is a feature removal, not a behavior-preserving cleanup: the `multi` compose profile, port 8100 and `GET /instances` no longer exist.

Removed:

- `app/multi_main.py`, `app/instances.py`, `app/config/instances.yaml` and `docs/instances.md`;
- the `agentos-api-multi` service and the `multi` profile in `compose.yaml`;
- the settings `IAASSIST_INSTANCES_CONFIG` and `PORT`, and the `RuntimeSettings.reload` property. Only `multi_main` read them. `example.env` was regenerated. Railway's own `PORT` variable is unaffected;
- `auth.dependencies.person_access_token` and `auth.issuer.verify`, whose only caller was the `/instances` route;
- tests that covered only removed code: `tests/unit/test_multi_instance_config.py`, `tests/http/test_instances_access.py`, `test_runtime_reload_flag`, and the `multi_main.py` case of three parametrized boot tests.

Kept on purpose:

- The code that tolerates a path prefix (the run and definition guards, per-AgentOS route closures, CORS on a parent app) and the tests that mount an app under `/full`. Only their comments changed. Removing that code would change behavior and was not asked for.
- `agentos-api-multi` in the `toolkits/ssrf.py` host denylist, its test and `docs/toolkits.md:95`. Dropping a name from a security denylist was not part of the request.
- `/healthz` in the auth public-path list.
- `docs/agent-runtime/DECISIONS.md` rows 67, 69 and 88 and `docs/release-notes/`, which are historical records and still mention the feature.
- The `ixora-<name>` branch for the MCP server name at `app/factory.py:463`. `app.main` always passes the default name, so the server is always named `ixora`; the docs now say only that.

Docs and comments: 42 files were reworded so nothing describes the removed feature. Two points to review:

- `docs/auth/security-model.md` and `docs/auth/operations.md` described a 30-second token cache limit across mounted instances. They now describe the same limit across API replicas that share one database. The code supports this (`auth/router.py` evicts agno's verifier cache only in the process that handled the revocation), but it is new wording in a security doc.
- `CLAUDE.md` lines 20 and 45 no longer name the `multi` profile or `app/multi_main.py`.

Verification after `3bca119`: ruff format, ruff lint, mypy (196 files), the three generated-file gates, the unit, HTTP and tools tiers (3,161 passed, seven fewer than before because of the deleted tests), coverage gate 94%, the YAML tier (437 passed) and the integration tier (397 passed). The integration tier ran before one unit test was deleted and was not rerun after. `docker compose config` could not validate `compose.yaml` here because the worktree has no `.env` file; the edit only deletes one service block and one comment line.

The ixora-cli and mintlify-docs repos have no reference to `multi_main`, the `multi` profile or `GET /instances`. Their `ixora instances` command is the CLI's own registry of deployments and is unrelated.

## Reverted attempts

No applied change broke verification, so nothing was reverted.

One proposal was refuted before it was applied: replacing a dict comprehension in `runtime/models.py:481` with `dict(rows)`. It fails `mypy`, because a SQLAlchemy `Row` is not a tuple type.

## Left for human review

### Verified safe, not applied

These passed the adversarial check. They were left because the gain is small, or because the change touches something this sweep was told not to change.

| Item | Files | What would change | Why it was left |
|---|---|---|---|
| Inert-kwargs shim | `agents/tools/ibmi/toolkit.py:232-239`, two unit tests | Delete the loop that discards `timeout_seconds`, `include_tools` and similar arguments. | Removing it changes error handling: a caller that still passes them would get a `TypeError`. Confirm no out-of-tree agent file passes them. |
| `MapepireConnection.cl` and `ClRequest` | `mapepire/connection.py:565`, `mapepire/protocol.py:77` | Delete the method, the request model, one test and the fake-daemon branches. | Only tests use it, but it looks like deliberate protocol coverage in a coverage-gated file. Confirm CL will keep running through SQL. |
| `except (ValueError, AttributeError)` | `auth/rate_limit.py:26` | Narrow to `ValueError`. | It changes error handling. |
| `get_embedder` parameters | `agents/base.py:203` | Drop `model_id` and `provider`; every caller passes none. | It changes the signature of a name in `__all__`. |
| Refusal route class | `connections/router.py`, `providers/router.py`, `toolkits/router.py` | One factory in `app/errors.py` for three identical `ApiRoute` subclasses (about 25 lines). | It adds a new abstraction. That is a design choice. |
| `scope_label` | `skills/store.py:235`, `toolkits/service.py:302` | Keep one copy. | It would make `toolkits` import `skills` for three lines. |
| `_quoted`, `_where`/`_scope`, bind-command lines | `auth/removal.py:353`, `app/manifest/compile.py:153`, `app/manifest/diff.py:70`, `runtime/resolve.py:398` | Share each two-to-five-line helper. | Two to four lines saved each, at the cost of a cross-module helper. |
| Module globals in `app/main.py` | `app/main.py:59-61` | Inline three single-use globals. | Style only, and `app/multi_main.py` uses the same pattern. |
| `dict(...)` literals | `agents/base.py:228,249` | Rewrite as dict literals. | Style only. |
| Fake agno model classes | `tests/http/test_company.py:246` and four others | One `FakeModel` base in `tests/fakes/` (about 80 lines). | It touches four test tiers at once. |
| Integration HTTP helpers | five files in `tests/integration` | Move `_bearer`, `_join`, `_mint` and `PASSWORD` to `conftest.py` (about 35 lines). | Small gain across five files. |
| CI workflow edits | `.github/workflows/tests.yml:63`, `docker-images.yml:54`, `tests.yml:50`, `validate.yml:39` | Delete the `htmlcov` upload step (no step creates `htmlcov/`), delete four unused job outputs, call `make lint` and `make test-cov` in place of the copied commands. | CI cannot be run from this branch. Any workflow edit also makes the next release rebuild every image. |
| Other unused package re-exports | `vault/__init__.py:12` (`VaultStatus`), `knowledge/__init__.py:3`, `workflows/agents/__init__.py:1`, `teams/__init__.py`, `mapepire/__init__.py` (`ColumnMetaData`, `QueryMetaData`) | Remove names nobody imports through the package. | Commit `6b11170` removed only the three cases the verifier confirmed. These were not put through that check; `teams` uses a lazy module `__getattr__`. |
| Second password check at boot | `app/_boot.py:129`, `app/_instance_secrets.py:12` | Drop the repeat call to `refuse_default_db_password()`. | It is a startup safety check, and no test covers the entry-point order. |
| `agent()`, `team()`, `workflow()` constructors | `app/packs/__init__.py:116-150` | One function with a kind argument. | They are the pack-authoring interface under `app/packs`. |
| Catalog share-lock check | `runtime/models.py:497-507,766-777` | Share the repeated row check. | The two error messages differ, so a merge needs a parameter for the message. |
| Duplicate HTTP test fixtures | `tests/http/test_approval_doors.py:74`, `test_assistant_approvals.py`, `test_continue_claim.py`, `tests/unit/test_approval_mode.py` | Move `ran`, `run_sql`, `child` and `app` to a shared conftest. | pytest fixture scope and override rules make this easy to get subtly wrong. |
| Small copied test helpers | `tests/unit/test_mapepire_client.py:473`, `test_mapepire_robustness.py:39`, three manifest HTTP tests | Share the autouse `_clean_registry` and `platform` fixtures. | Two to four lines each. |
| `const { ...cleanData } = parsedData` | `carbon-ui/src/hooks/useAIResponseStream.tsx` | Replace the copy with a plain reference. | The destructure throws on null data, and that throw is what makes the parser skip a malformed chunk. Removing it changes behavior. |
| Unneeded `export` keywords | `carbon-ui/src/lib/auth.ts:5`, `store.ts:202`, `lib/authSession.ts`, `hooks/useStudioStream.ts:12` | Drop `export` on names used only in their own file. | No lines saved. |
| Repeated markup in system-ui | `_archive/system-ui/src/components/ConnectionForm.tsx:33`, `CreateKeyDialog.tsx:66` | Share the input class string and dialog chrome. | The whole app may be removed (see below). |
| `ARG PPC64LE_WHEELS` | `Dockerfile.pgvector:4` | Delete the unused build argument. | No image build was run, and a Dockerfile edit forces a full image rebuild at the next release. |

### Needs a product or design decision

| Item | Files | Question |
|---|---|---|
| Security Assessment workflow | `app/packs/catalog/ibmi_core.py:55`, `workflows/security_assessment.py`, `workflows/agents/`, `app/config/app.yaml:22` | The pack entry is commented out, so the workflow, its two agents, their team-member copies and `SECURITY_MODEL_STR` are unreachable. Ship it or remove it? |
| Studio agent | `agents/ibmi_studio_agent.py` | No pack deploys `ibmi-agent-builder`. |
| Gated pages | `carbon-ui/src/lib/features.ts:9` | `STUDIO_PAGE_ENABLED` and `MEMORY_PAGE_ENABLED` are always false, so `/studio`, `/memory` and `useStudioStream` are unreachable. `/metrics` and `/settings` are placeholders. |
| `selectedToolCalls` | `carbon-ui/src/store.ts:47` | `setSelectedToolCalls` is never called, so the tool-call panel is empty after a run ends. This reads as a bug, not as dead code. |
| `authTokenExpiresAt` | `carbon-ui/src/store.ts:37` | Written, never read. It is in the persisted store, so removing it changes the stored shape. |
| `LearningConfig` options | `learning/factory.py:102-147` | Several schema and mode fields are never set to a non-default value. |
| `ibmi_agent.py` singletons | `agents/ibmi_agent.py:96-144` | It is the only built-in agent with factories plus "backward-compat" module singletons. The canonical pattern is `agents/ibmi_sysadmin_agent.py`. |
| Test-only production code | `app/packs/__init__.py:273` (`resolve_selection`), `runtime/models.py:551` (`ModelWiring.resolve`), `connections/service.py:177` (`Connection.access`), `mapepire/pool.py:459` (`warm`, `stats`), `auth/principals.py:849` (`actor=` parameters), `app/manifest/ibm_services.py:41` (`doc`) | Each is used only by tests, docs or the bench script. Each could be a deliberate seam. |
| Migration shims | `skills/store.py:107-180`, `db/tables.py:567` | The pre-scope `ixora_skills` upgrade and the drop of `ixora.access_tokens` serve older databases. Confirm no deployed database still needs them. |
| Stale structural eval checks | `evals/structural.py:23-33,138-147` | Two checks assert strings that the code no longer uses. Fixing them changes eval results. |
| `scripts/validate.sh`, `scripts/format.sh` | `scripts/` | A third copy of the lint gate, and it skips the format check. Does anyone still run them? |
| `Configure git` step | `.github/workflows/release.yml:57` | The release job no longer commits, so the identity may be unneeded. |
| `/app/.ixora/user_tools` | `Dockerfile:59` | The image creates a directory nothing reads. |
| `ixora stack` mentions | `dev/sandbox/sbx:182`, `scripts/railway_up.sh:138` | Stale if v1 drops the `ixora stack` commands. |
| Doc links into ixora-cli | `docs/auth/reference.md:145`, `docs/auth/README.md:115` | They point at per-command pages in the ixora-cli repo. That repo was not checked. |
| `tests/test_structured_outputs.py` | `tests/` | Three of four tests call the live Anthropic API and test the vendor, not Ixora. |
| `TEMPLATE_PACK` | `app/packs/catalog/template.py:24` | Nothing imports it. It is a documented worked example, kept out of `ALL_PACKS` on purpose. Keep it unless the example moves to the docs. |
| `RunEvent` members | `carbon-ui/src/types/os.ts:111` | Four unused members. The enum mirrors agno's wire event names, so they were kept. |

### Out of scope by earlier decision

- `services/rag-api`, `tools/rag` and `scripts/rag_export_opensearch.py`: the RAG pipeline stays in-tree. `rag_export_opensearch.py` imports `opensearchpy`, which is not a declared dependency.
- `_archive/` (210 files) and `.agents/`: both are excluded from lint by design. Every `_archive` agent imports a `learnings` package that no longer exists, so none of them can be imported.
- Python dependencies: `deptry` flags ten runtime packages as unused (`duckduckgo-search`, `slack-sdk`, `opentelemetry-*`, `openinference-instrumentation-agno`, `anthropic`, `python-dotenv`, `ollama`, `google-genai`, `a2a-sdk`). agno loads most of them at runtime. Removing any of them needs `uv lock`, a requirements regeneration and an image rebuild that no test covers.
- Config fields in `config/*.py`: they are operator-facing and mirrored in `example.env`. `RuntimeSettings.data_dir` is never read, but its alias feeds the refused-secret-name list in `vault/env.py`.
- `.agents/skills/agno-style/SKILL.md:77` still names `restore_wildcard_cors`. The function is now `restore_cors`. The file is under `.agents/`, so it was not edited.
- The 33 `noqa` comments for rules the project does not enable (for example `BLE001`): they document intent.

### False positives confirmed

Most of the 178 `vulture` hits in source are FastAPI route handlers, pydantic fields and validators, exception handlers and module `__getattr__` functions. They are used. Two tool suggestions would break the code: `ruff C416` at `auth/service_accounts.py:148` and `vault/service.py:87` (`dict(rows)` on a `CursorResult` fails at runtime), and `RET504` at `connections/explore.py:243` (the `finally` block reads the variable). `knip` reports `@carbon/styles` as unused, but `globals.css:5` imports it.

### Visual checks to do

- Fonts on any carbon-ui page, after the removal of `@ibm/plex` and `sassOptions`.
- `/sessions`: row select and batch delete.
- Chat with tool calls and code blocks, in light and dark mode.
- The date columns on `/traces` and `/knowledge`.

## Observations

- **`pyproject.toml` package list.** `[tool.setuptools.packages.find]` omits `runtime`, `connections`, `providers`, `toolkits`, `skills`, `vault`, `mapepire` and `registry`. The project name is still `agentos-docker` and the author is still Agno.
- **Starlette, pydantic, PyYAML and psycopg are imported but not declared.** They arrive through agno and FastAPI.
- **Two copies of the stream event loop.** `handleStreamResponse` and `continueRun` in `carbon-ui/src/hooks/useAIStreamHandler.tsx` each carry an event handler of about 270 and 140 lines. The copies have drifted.
- **Nine settings classes repeat the same six-line `SettingsConfigDict`.** A shared base class would remove about 45 lines.
- **Three fake Mapepire daemons** in the tests implement the same wire protocol.
- **Two builders for the learned-knowledge base.** `learning/_storage.py` and `learning/knowledge.py` each construct it.
- **`_agent_not_found` and the endpoint-name pattern are each defined twice** (`app/agents_builder_router.py:43` and `runtime/router.py:273`; `config/models.py:23` and `providers/kinds.py:43`).
- **Large modules.** `auth/principals.py` is about 1,300 lines and `toolkits/service.py` about 1,050.
- **CI repeats the Makefile.** `tests.yml` and `validate.yml` copy the commands of `make test-cov` and `make lint`, so the coverage include list exists in two places.
- **No frontend CI.** `tests.yml` ignores `carbon-ui/**` and `system-ui/**`, and no workflow runs their tests, lint or type check.
- **Six older cleanup branches** (`cleanup/agents`, `app`, `carbon-ui`, `db`, `system-ui`, `tools-py`) date from June 2026 and were never merged. They branch from a commit far behind `v1-dev`.
