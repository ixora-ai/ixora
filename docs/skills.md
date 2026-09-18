# Platform Skills

A **platform skill** is an [Agent Skills](https://docs.agno.com/skills/overview)-style folder — `SKILL.md` with YAML frontmatter plus optional `references/` and `scripts/` — uploaded to the stack so DB-backed agents can use it by name. agno 3.0 ships only a filesystem loader (`LocalSkills`) and no store, so Ixora owns the store, the routes and (in the next PR of ixora#275) the loader that attaches stored skills to DB-backed agents at load time.

Two tiers, one table:

| Tier | Rows | Who can reference it |
|---|---|---|
| **Builtin** | the repo's `.skills/` tree, seeded at API boot as `builtin` shared rows (`user_id IS NULL`), re-versioned whenever a folder's content hash changes | everyone; names are **reserved** — a push with a builtin name is a 409 |
| **Uploaded** | `POST /skills` bundles, versioned per `(name, owner)` | the owner, and everyone when the row is shared (`user_id IS NULL`) |

Visibility copies agno's components rules: an unscoped caller (isolation off, or admin) sees and may write every row; a scoped caller sees `user_id IS NULL OR user_id = me`, may delete only owned rows (403 on a shared one) and never sees another owner's row (404). An owned row **shadows** a shared one of the same name. Creates stamp `request.state.user_id` — what `APIKeyAuthMiddleware` sets, `None` on the unauthenticated local stack — exactly like `POST /components`.

**Scripts are stored and readable, never executed** by the platform in v1: running uploaded code inside `agentos-api` is not acceptable for remote multi-user stacks, and agno's `get_skill_script(execute=True)` is a plain subprocess in the API process.

## Routes

| Route | Behavior |
|---|---|
| `POST /skills` `{name?, files: {"SKILL.md": …, "references/x.md": …, "scripts/y.py": …}}` | Validates the bundle with agno's own frontmatter rules (`agno.skills.validator`), then stores it as the next version of `(name, owner)`. **Idempotent by content hash**: an identical bundle answers `action: "unchanged"` with the existing version. `name` is the fallback when the frontmatter has none (the folder name, as `LocalSkills` does). 201; 400 with an `errors` list; 409 for a reserved name. |
| `GET /skills` | Latest visible version of every name (owned rows shadow shared). |
| `GET /skills/{name}?version=&files=` | One version (latest by default) with the owner's `versions` list; `files=true` includes contents. |
| `DELETE /skills/{name}` | Deletes every version of the caller's row. 409 for builtin, 403 for a shared row under scoping, 404 when invisible. |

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

Code: `skills/store.py` (DDL, parser, `SkillsStore`), `skills/router.py`. Tests: `tests/unit/test_skills_parse.py`, `tests/http/test_skills_router.py`, `tests/integration/test_skills_store.py`.
