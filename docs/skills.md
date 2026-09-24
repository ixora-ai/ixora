# Platform Skills

A **platform skill** is an [Agent Skills](https://docs.agno.com/skills/overview) folder stored on the instance: a `SKILL.md` with YAML frontmatter, plus optional `references/` and `scripts/`. Manifest agents reference platform skills by name. agno 3.0 ships a filesystem loader (`LocalSkills`) but no store, so Ixora provides the store (`skills/store.py`), the routes (`skills/router.py`), and the loader that attaches stored skills to agents (`skills/loader.py`).

Code-defined agents do not use the store. They load their skills straight from `.skills/` with `LocalSkills` (see [agents.md](agents.md)).

## Builtin and uploaded skills

| Kind | Where it comes from | Who can reference it |
|---|---|---|
| Builtin | Each folder in the repo's `.skills/`, seeded at API boot (`app.main` and `app.multi_main`) as a shared row. A folder whose content hash changed becomes the next version. | Everyone. The names are reserved: pushing a builtin name returns 409. |
| Uploaded | `POST /skills` (`ixora agents skills push <dir>`), versioned per name and owner. | The owner. A row with no owner is shared with everyone. |

Visibility follows agno's rules for components:

- An admin, or any caller when user isolation is off, sees and may change every row.
- Other callers see shared rows (`user_id IS NULL`) and their own. Another owner's row is invisible (404). A shared row cannot be deleted by them (403).
- An owned row shadows a shared row with the same name.

A push is owned by the caller: `request.state.user_id`, which agno's auth middleware sets to the person's name or `sa:<name>` for a service account. Under `IXORA_AUTH=none` it is unset, so the row is shared.

**Scripts are stored and readable, never executed.** The platform refuses `execute=True`: running uploaded code inside `agentos-api` is not acceptable on a shared instance.

## Use a skill in a manifest

```yaml
skills:
  - ibmi                              # latest visible version, pinned at apply
  - {name: ops-runbook, version: 3}   # a specific version
  - {path: ./skills/my-skill}         # the CLI pushes this folder first, then sends its name and version
```

`POST /manifests:apply` and `POST /manifests:diff` resolve each name to the latest version the caller can see and pin it. The agent keeps that version until its manifest is applied again. An unknown name is a 400 that says how to fix it. The compiled config stores the pins in `dependencies.skills: [{id, name, version}]`. `dependencies` survives `Agent.from_dict` and is a protected key, so `options:` cannot overwrite it.

## How skills reach a running agent

agno's `Agent.from_dict` never restores `skills`. `app/_agent_load.py`, installed by `app/_startup.py`, wraps `agno.agent._storage.from_dict`, which every load path calls, standalone agents and team members alike. After agno builds the agent, the wrapper reads `dependencies.skills` and sets `agent.skills` to a cached `PlatformSkills`:

- `StoredSkills` writes each stored version once to a RAM-backed cache directory (`/dev/shm/ixora-skills`, or the OS temp directory without `/dev/shm`), so agno's path-checked `get_skill_reference` works unchanged.
- `get_skill_script` refuses `execute=True`.
- agno reads `agent.skills` on every run, so the skill catalog in the system prompt and the `get_skill_instructions`, `get_skill_reference`, and `get_skill_script` tools appear on the next run with no restart.

If a pinned row is gone, the loader logs a warning and skips it; the run continues.

When agno resolves `skills` through the registry in `from_dict`, as it does `learning`, this patch can be removed.

## New versions and deletes

- A push answers with `referenced_by`: every component whose current config pins any version of the skill, with the pinned version. The CLI prints the agents still on an older version. They move only when their manifest is applied again. A by-name reference then resolves to the latest version; `{name, version}` stays pinned.
- `DELETE /skills/{name}` returns 409 and names the components while any component's current config references the skill. Apply those agents without it first.

## Routes

| Route | Behavior |
|---|---|
| `POST /skills` | Body: `{name?, files: {"SKILL.md": ..., "references/x.md": ..., "scripts/y.py": ...}}`. Validates with agno's frontmatter rules (`agno.skills.validator`) and stores the next version of the name for the caller. Idempotent by content hash: an identical bundle answers `action: "unchanged"` with the existing version. `name` is used only when the frontmatter has none. Returns 201; 400 with an `errors` list; 409 for a builtin name. |
| `GET /skills` | The latest visible version of each name. |
| `GET /skills/{name}?version=&files=` | One version (latest by default) and the owner's list of versions. `files=true` adds file contents. |
| `DELETE /skills/{name}` | Deletes every version of the caller's row. 409 for a builtin or a referenced skill, 403 for a shared row (non-admin callers under user isolation), 404 when not visible. |

Members hold `skills:read`, `skills:write`, and `skills:delete`. Files travel in the request body, so `ixora agents skills push ./my-skill` works against a remote instance.

Limits:

- At most 64 files and 1 MiB per bundle.
- Only `SKILL.md`, `references/**`, and `scripts/**` are stored. Any other path is a 400, so a stray `README.md` fails loudly.
- Paths must be relative, use `/`, and contain no `..`.

## Storage

Table `ixora_skills` in the main database's `public` schema. `db/migrate.py:migrate_databases()` creates it at boot with `IF NOT EXISTS` DDL (`skills.store.ensure_skills_table`).

| Column | Notes |
|---|---|
| `id` UUID | What an agent config references (`dependencies.skills[].id`). |
| `name`, `version` | Versions are append-only per owner; unique on `(name, version, COALESCE(user_id, ''))`. |
| `user_id` | `NULL` means shared. |
| `builtin` | Seeded from `.skills/`; reserved name, cannot be deleted. |
| `description`, `instructions` | The frontmatter description and the `SKILL.md` body. |
| `frontmatter` JSONB | License, compatibility, allowed-tools, metadata. |
| `files` JSONB | `{relative_path: text}`. |
| `content_hash` | SHA-256 over the sorted `(path, content)` pairs. |

Code: `skills/store.py`, `skills/router.py`, `skills/loader.py`, `app/_agent_load.py`. Tests: `tests/unit/test_skills_parse.py`, `tests/unit/test_skills_loader.py`, `tests/http/test_skills_router.py`, `tests/integration/test_skills_store.py`, `tests/integration/test_skills_attach.py`.
