# Platform Skills

A **platform skill** is an [Agent Skills](https://docs.agno.com/skills/overview) folder stored on the instance: a `SKILL.md` with YAML frontmatter, plus optional `references/` and `scripts/`. Manifest agents reference platform skills by name. agno 3.0 ships a filesystem loader (`LocalSkills`) but no store, so Ixora provides the store (`skills/store.py`), the routes (`skills/router.py`), the secret scan (`skills/secret_scan.py`), and the loader that attaches stored skills to agents (`skills/loader.py`).

Code-defined agents do not use the store. They load their skills straight from `.skills/` with `LocalSkills` (see [agents.md](agents.md)).

## Ownership and visibility

Every skill on the instance is visible to everyone. Any caller can list it, read it, and reference it from a manifest. Only the definition is shared: runs that use a skill keep their sessions and memories per user, like every other run.

Each skill name has one owner:

- **The first push claims the name.** The owner is the caller as agno records it (`request.state.user_id`): the person's name, or `sa:<name>` when a service account pushes. Agent owners are recorded the same way. `GET /skills` and `GET /skills/{name}` return it as `owner`.
- **Only the owner or an admin pushes new versions or deletes the skill.** Anyone else gets 409 `skill_name_taken` on push (the body's `detail` and `owner` name the owner), even when the content is unchanged, and 403 `not_skill_owner` on delete. An admin's push adds a version under the existing owner; the name does not move to the admin.
- **Builtin names are reserved.** Nobody can push them, admins included (409 `skill_name_reserved`).

An admin is a caller that agno's `get_scoped_user_id` leaves unscoped. Under `IXORA_AUTH=none` every caller is the admin `local` and agno records no name, so a skill pushed there has no owner.

| Kind | Where it comes from | Owner |
|---|---|---|
| Builtin | Each folder in the repo's `.skills/`, seeded at API boot (`app.main` and `app.multi_main`). A folder whose content hash changed becomes the next version. | None (`owner: null`, `builtin: true`) |
| Uploaded | `POST /skills` (`ixora agents skills push <dir>`), versioned per name. | Whoever pushed the name first |

When a user already owns the name of a `.skills/` folder, seeding skips that folder and logs a WARNING; the name stays with the user. To seed the builtin, an admin deletes the user's skill and restarts the API.

**Scripts are stored and readable, never executed.** The platform refuses `execute=True`: running uploaded code inside `agentos-api` is not acceptable on a shared instance.

## Secret scan

Every user can read every skill, so a push is refused when a line in the bundle looks like a credential. `skills/secret_scan.py` checks each line of each file against these shapes:

| Kind | What it matches |
|---|---|
| private key | `-----BEGIN … PRIVATE KEY-----` |
| AWS access key | `AKIA` or `ASIA` and 16 upper-case letters or digits |
| GitHub token | `ghp_`, `gho_`, `ghu_`, `ghs_`, or `ghr_` and 36 or more characters; `github_pat_` |
| Anthropic key | `sk-ant-` and 20 or more characters |
| OpenAI key | `sk-` or `sk-proj-` and 20 or more characters |
| Slack token | `xoxa-`, `xoxb-`, `xoxp-`, `xoxr-`, or `xoxs-` |
| Google API key | `AIza` and 35 characters |
| JWT | three base64url segments, the first two starting with `eyJ` |
| ixora key | an `ixp_` sign-in key or an `ixc_` one-time code |

- A token shape must start a word, so prose such as `task-management-for-operators` is not an OpenAI key. There is no generic `password=` rule: it matches documentation far more often than secrets.
- The scan does not compare lines with the values the vault holds. A refusal would tell any member which of their guesses is another user's stored secret.
- The refusal is 400 `skill_secret_detected`. `detail` lists each line as `file:line (kind)`, for example `references/setup.md:12 (GitHub token); SKILL.md:3 (AWS access key)`. The matched value is never returned or logged.
- The scan runs for admins too. Builtin seeding skips it.

## Use a skill in a manifest

```yaml
skills:
  - ibmi                              # the latest version, pinned at apply
  - {name: ops-runbook, version: 3}   # a specific version
  - {path: ./skills/my-skill}         # the CLI pushes this folder first, then sends its name and version
```

`POST /manifests:apply` and `POST /manifests:diff` resolve each name against every skill on the instance and pin the latest version, or the version named. The agent keeps that version until its manifest is applied again. An unknown name is a 400 that says how to fix it. The compiled config stores the pins in `dependencies.skills: [{id, name, version}]`. `dependencies` survives `Agent.from_dict` and is a protected key, so `options:` cannot overwrite it.

## How skills reach a running agent

agno's `Agent.from_dict` never restores `skills`. `app/_agent_load.py`, installed by `app/_startup.py`, wraps `agno.agent._storage.from_dict`, which every load path calls, standalone agents and team members alike. After agno builds the agent, the wrapper reads `dependencies.skills` and sets `agent.skills` to a cached `PlatformSkills`:

- `StoredSkills` writes each stored version once to a RAM-backed cache directory (`/dev/shm/ixora-skills`, or the OS temp directory without `/dev/shm`), so agno's path-checked `get_skill_reference` works unchanged.
- `get_skill_script` refuses `execute=True`.
- agno reads `agent.skills` on every run, so the skill catalog in the system prompt and the `get_skill_instructions`, `get_skill_reference`, and `get_skill_script` tools appear on the next run with no restart.

Pins are row ids. If a pinned row is gone, the loader logs a warning and skips it; the run continues.

When agno resolves `skills` through the registry in `from_dict`, as it does `learning`, this patch can be removed.

## New versions and deletes

- A push answers with `referenced_by`: every component whose current config pins any version of the skill, with the pinned version. The CLI prints the agents still on an older version. They move only when their manifest is applied again. A by-name reference then resolves to the latest version; `{name, version}` stays pinned.
- `DELETE /skills/{name}` deletes every version. While any component's current config references the skill, it returns 409 `skill_in_use` and names the components. Apply those agents without it first.

## Routes

| Route | Behavior |
|---|---|
| `POST /skills` | Body: `{name?, files: {"SKILL.md": ..., "references/x.md": ..., "scripts/y.py": ...}}`. Validates with agno's frontmatter rules (`agno.skills.validator`), scans for secrets, and stores the next version of the name. The first push claims the name for the caller. Idempotent by content hash: an identical bundle answers `action: "unchanged"` with the existing version. `name` is used only when the frontmatter has none. Returns 201 with `action` and `referenced_by`. Refusals: 400 `skill_invalid` (the errors joined with `; `), 400 `skill_secret_detected`, 409 `skill_name_taken` (with `owner`), 409 `skill_name_reserved`. |
| `GET /skills` | The latest version of every skill, sorted by name. |
| `GET /skills/{name}?version=&files=` | One version (latest by default) and `versions`, the name's version numbers. `files=true` adds file contents. 404 `skill_not_found`. |
| `DELETE /skills/{name}` | Deletes every version. Refusals, checked in this order: 404 `skill_not_found`, 409 `skill_builtin`, 403 `not_skill_owner`, 409 `skill_in_use`. |

A skill in a response is `{id, name, version, owner, builtin, description, frontmatter, scripts, references, content_hash, created_at, files?}`.

Members hold `skills:read`, `skills:write`, and `skills:delete`; the handlers enforce ownership. Files travel in the request body, so `ixora agents skills push ./my-skill` works against a remote instance.

Limits:

- At most 64 files and 1 MiB per bundle.
- Only `SKILL.md`, `references/**`, and `scripts/**` are stored. Any other path is a 400, so a stray `README.md` fails loudly.
- Paths must be relative, use `/`, and contain no `..`.

## Storage

Table `ixora_skills` in the main database's `public` schema. `db/migrate.py:migrate_databases()` creates it at boot (`skills.store.migrate_skills_table`), under the boot lock. Each store the API builds (one per request) runs only the `IF NOT EXISTS` DDL (`skills.store.ensure_skills_table`).

| Column | Notes |
|---|---|
| `id` UUID | What an agent config references (`dependencies.skills[].id`). |
| `name`, `version` | Versions are append-only per name; unique on `(name, version)` (`uq_ixora_skills_name_version`). Two first pushes of a name that race collide here, and the loser gets 409 `skill_name_taken`. |
| `user_id` | The owner, the same on every row of a name. `NULL` for a builtin skill and for a push under `IXORA_AUTH=none`. |
| `builtin` | Seeded from `.skills/`; reserved name, cannot be deleted. |
| `description`, `instructions` | The frontmatter description and the `SKILL.md` body. |
| `frontmatter` JSONB | License, compatibility, allowed-tools, metadata. |
| `files` JSONB | `{relative_path: text}`. |
| `content_hash` | SHA-256 over the sorted `(path, content)` pairs. |

Earlier builds versioned each name per owner, so an existing database can hold one name under several owners. `migrate_skills_table` resolves that at boot before it builds the unique index, in one transaction:

1. For each name held by more than one owner, it keeps the builtin owner, or else the owner whose first row is oldest.
2. It deletes the other owners' rows and logs one WARNING per deleted owner, with the name, the kept and deleted owners, and the deleted versions and ids.
3. It drops the old index `uq_ixora_skills_name_version_owner` and creates `uq_ixora_skills_name_version`.

A second run changes nothing. An agent pinned to a deleted row loads without that skill (the loader logs it); apply its manifest again to pin the kept version.

Code: `skills/store.py`, `skills/router.py`, `skills/secret_scan.py`, `skills/loader.py`, `app/_agent_load.py`. Tests: `tests/unit/test_skills_parse.py`, `tests/unit/test_skills_secret_scan.py`, `tests/unit/test_skills_loader.py`, `tests/http/test_skills_router.py`, `tests/integration/test_skills_store.py`, `tests/integration/test_skills_attach.py`.
