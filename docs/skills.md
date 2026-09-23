# Platform Skills

A **platform skill** is an [Agent Skills](https://docs.agno.com/skills/overview)-style folder — `SKILL.md` with YAML frontmatter plus optional `references/` and `scripts/` — uploaded to the stack so DB-backed agents can use it by name. agno 3.0 ships only a filesystem loader (`LocalSkills`) and no store, so Ixora owns the store, the routes and (in the next PR of ixora#275) the loader that attaches stored skills to DB-backed agents at load time.

Two tiers, one table:

| Tier | Rows | Who can reference it |
|---|---|---|
| **Builtin** | the repo's `.skills/` tree, seeded at API boot as `builtin` shared rows (`user_id IS NULL`), re-versioned whenever a folder's content hash changes | everyone; names are **reserved** — a push with a builtin name is a 409 |
| **Uploaded** | `POST /skills` bundles, versioned per `(name, owner)` | the owner, and everyone when the row is shared (`user_id IS NULL`) |

Visibility copies agno's components rules: an unscoped caller (isolation off, or admin) sees and may write every row; a scoped caller sees `user_id IS NULL OR user_id = me`, may delete only owned rows (403 on a shared one) and never sees another owner's row (404). An owned row **shadows** a shared one of the same name. Creates stamp `request.state.user_id` — agno's `user_id` for the caller (the person's name, or `sa:<name>` for a service account), which agno's `AuthMiddleware` sets (under `IXORA_AUTH=none`, whatever the client sends, often `None`) — exactly like `POST /components`.

**Scripts are stored and readable, never executed** by the platform in v1: running uploaded code inside `agentos-api` is not acceptable for remote multi-user stacks, and agno's `get_skill_script(execute=True)` is a plain subprocess in the API process.

## Using a skill in an agent manifest

```yaml
skills:
  - ibmi                              # builtin, latest version, pinned at compile time
  - {name: ops-runbook, version: 3}   # pin a version
  - {path: ./skills/my-skill}         # CLI pushes it first, then rewrites to a name
```

`POST /manifests:apply` (and `:diff`) resolves each name to the latest version **visible to the caller** (owned rows shadow shared ones) and pins it, so the agent keeps that version until it is re-applied; an unknown name is a 400 that names the fix. The compiled config carries the marker `dependencies.skills: [{id, name, version}]` — `dependencies` round-trips through `Agent.from_dict` untouched and is a protected key, so `options` cannot inject it.

## How skills reach a running agent

agno never restores `skills` in `Agent.from_dict`, so `app/_agent_load.py` (installed from `app/_startup.py`) wraps `agno.agent._storage.from_dict` — the function `Agent.from_dict` calls through a late module-attribute lookup, so one patch covers standalone DB agents and team members alike. After the original builds the agent it reads the marker and sets `agent.skills` to a cached `PlatformSkills` (`skills/loader.py`): a `Skills` over `StoredSkills`, a loader that materializes each row once under a RAM-backed cache dir (`/dev/shm/ixora-skills`, or the OS temp dir) so agno's own path-checked `get_skill_reference` keeps working, and whose `get_skill_script` refuses `execute=True`. agno reads `agent.skills` lazily on every run — the system-prompt catalog and the three `get_skill_*` tools appear on the next run, no restart.

A push answers with `referenced_by`: every component whose **current** config pins any version of that skill, with the pinned version. Pushing version N+1 therefore names the agents still on N — the CLI prints them as a warning — and they stay on N until their manifest is re-applied (a by-name reference re-resolves to the latest version at compile time; `{name, version}` stays pinned).

A skill referenced by any component's **current** config cannot be deleted (`DELETE /skills/{name}` → 409 naming the components); re-apply those agents without it first. A row that disappears anyway is skipped with a warning at load time rather than failing the run.

Upstream follow-up: agno resolving `skills` in `from_dict` through the `Registry` (like `learning`) would let the patch go.

## Routes

| Route | Behavior |
|---|---|
| `POST /skills` `{name?, files: {"SKILL.md": …, "references/x.md": …, "scripts/y.py": …}}` | Validates the bundle with agno's own frontmatter rules (`agno.skills.validator`), then stores it as the next version of `(name, owner)`. **Idempotent by content hash**: an identical bundle answers `action: "unchanged"` with the existing version. `name` is the fallback when the frontmatter has none (the folder name, as `LocalSkills` does). 201; 400 with an `errors` list; 409 for a reserved name. |
| `GET /skills` | Latest visible version of every name (owned rows shadow shared). |
| `GET /skills/{name}?version=&files=` | One version (latest by default) with the owner's `versions` list; `files=true` includes contents. |
| `DELETE /skills/{name}` | Deletes every version of the caller's row. 409 for builtin or while a component's current config references it, 403 for a shared row under scoping, 404 when invisible. |

Files travel in the request body, never on a shared filesystem, so `ixora agents skills push ./my-skill` works unchanged against a remote `--url` target.

Limits: at most 64 files and 1 MiB per bundle; only `SKILL.md`, `references/**` and `scripts/**` are stored (anything else is a 400, so a stray `README.md` fails loudly rather than being silently dropped); paths must be relative and `..`-free.

## Storage

`ixora_skills` in the main Postgres database (public schema, next to `api_keys`), created by `db/migrate.py:ensure_ixora_tables()` at boot with `IF NOT EXISTS` DDL:

| Column | Notes |
|---|---|
| `id` UUID | what an agent config will reference (`dependencies.skills[].id`) |
| `name`, `version` | append-only per owner; unique on `(name, version, COALESCE(user_id, ''))` |
| `user_id` | `NULL` = shared |
| `builtin` | seeded from `.skills/`; reserved name, undeletable |
| `description`, `instructions` | frontmatter description and the `SKILL.md` body |
| `frontmatter` JSONB | license, compatibility, allowed-tools, metadata |
| `files` JSONB | `{relative_path: text}` |
| `content_hash` | sha256 over sorted `(path, content)` pairs |

Code: `skills/store.py` (DDL, parser, `SkillsStore`), `skills/router.py`, `skills/loader.py`, `app/_agent_load.py`. Tests: `tests/unit/test_skills_parse.py`, `tests/unit/test_skills_loader.py`, `tests/http/test_skills_router.py`, `tests/integration/test_skills_store.py`, `tests/integration/test_skills_attach.py`.
