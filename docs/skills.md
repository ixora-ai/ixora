# Platform Skills

A **platform skill** is an [Agent Skills](https://docs.agno.com/skills/overview) folder stored on the instance: a `SKILL.md` with YAML frontmatter, plus optional `references/` and `scripts/`. Manifest agents reference platform skills by name. agno 3.0 ships a filesystem loader (`LocalSkills`) but no store, so Ixora provides the store (`skills/store.py`), the routes (`skills/router.py`), the secret scan (`skills/secret_scan.py`), and the loader that attaches stored skills to agents (`skills/loader.py`).

Code-defined agents do not use the store. They load their skills straight from `.skills/` with `LocalSkills` (see [agents.md](agents.md)).

## Scopes

Every skill lives in one scope:

| Scope | Where it comes from | Who pushes and deletes | Who sees and uses it |
|---|---|---|---|
| `builtin` | Each folder in the repo's `.skills/`, seeded at API boot. A folder whose content hash changed becomes the next version | Nobody (the image) | Everyone |
| `instance` | `POST /skills` with `scope: "instance"` (`ixora agents skills push <dir> --scope instance`) | Admins | Everyone |
| `personal` | `POST /skills` (the default scope) | Its owner pushes; the owner or an admin deletes | Everyone reads it; a bare name resolves to it only for its owner |

- **Names are unique within a scope**, never across scopes. `builtin`, `instance`, and each person's `personal` scope are separate namespaces, so seeding never clashes with user content and two people can both have an `ops-runbook`.
- **A name resolves for the caller**, most specific first: their personal skill, then the instance one, then the builtin one. An instance skill may take a builtin's name; it then wins for everyone without a personal skill of that name (an admin can customise `ibmi` for the shop).
- **The owner** of a personal skill is the principal who pushed it. A service account pushes into its person's scope.
- **Every member lists and reads every skill**, personal ones included. Skills carry no credentials (a push with a key-shaped secret is refused), so the instance is one workspace for them. Another member's personal skill is addressed by its owner: `?owner=<person>` on the routes, `owner/name` in a manifest. A bare name never reaches it.
- Only the definition is shared: runs that use a skill keep their sessions and memories per user, like every other run.

**Scripts are stored and readable, never executed.** The platform refuses `execute=True`: running uploaded code inside `agentos-api` is not acceptable on a shared instance.

## Secret scan

Every member reads every skill, so a push is refused when a line in the bundle looks like a credential. `skills/secret_scan.py` checks each line of each file against these shapes:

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
| agno service-account token | `agno_pat_` and 40 or more letters or digits |
| password | a CL or SQL password parameter with a value: `PASSWORD(x)`, `NEWPWD(x)`, `CRTUSRPRF USER x`, `SET ENCRYPTION PASSWORD 'x'`, a literal in `ENCRYPT_*`/`DECRYPT_*`, `PASSWORD => 'x'` (see [architecture.md](architecture.md#redaction)). Special values (`*NONE`) and variables (`&PW`) pass |

- A token shape must start a word, so prose such as `task-management-for-operators` is not an OpenAI key. There is no generic `password=` rule: it matches documentation far more often than secrets.
- The scan does not compare lines with the values the vault holds. A refusal would tell any member which of their guesses is another user's stored secret.
- The refusal is 400 `skill_secret_detected`. `detail` lists each line as `file:line (kind)`, for example `references/setup.md:12 (GitHub token); SKILL.md:3 (AWS access key)`. The matched value is never returned or logged.
- The scan runs on every push to `personal` or `instance`, admins included. Builtin seeding skips it.
- The same scan refuses a manifest whose `instructions` or `description` carry a finding ([agent-builder.md](agent-builder.md)), and masks the findings in learnings ([learning.md](learning.md#storage)).

## Use a skill in a manifest

```yaml
skills:
  - ibmi                              # the latest version, pinned at apply
  - {name: ops-runbook, version: 3}   # a specific version
  - {name: ibmi, scope: builtin}      # only this scope
  - alice/order-rules                 # alice's personal skill; same as {name: order-rules, owner: alice}
  - {path: ./skills/my-skill}         # the CLI pushes this folder to your personal scope first, then sends its name and version
```

`POST /manifests:apply` and `POST /manifests:diff` resolve each name for the applier (their personal skill, then the instance one, then the builtin one, or only `scope`) and pin the latest version in that scope, or the version named. The agent keeps that version until its manifest is applied again. An unknown name is a 400 that says how to fix it.

- **Another member's skill.** A bare name never resolves to another member's personal skill. Name it `owner/name` (string form) or `{name, owner}` (object form, which also takes `version`). `owner` implies `scope: personal`; `owner` with `scope: instance` or `builtin`, or with `path`, is refused. Skill names cannot contain `/`, so the string form is unambiguous.
- **The owner's later pushes** do not reach your agent until you apply again: apply pins by id.

- The compiled config stores the pins in `dependencies.skills: [{id, name, version}]`. `dependencies` survives `Agent.from_dict` and is a protected key, so `options:` cannot overwrite it.
- The definition records each skill's scope (and the person, for a personal one). The same manifest applied by someone whose name resolves to another scope is a new version, and diff says so: `skill ibmi (builtin) v1 → (personal: alice) v1`.
- The apply and diff result lists `skills: [{name, scope, owner, version}]`.

## How skills reach a running agent

agno's `Agent.from_dict` never restores `skills`. `app/_agent_load.py`, installed by `app/_startup.py`, wraps `agno.agent._storage.from_dict`, which every load path calls, standalone agents and team members alike. After agno builds the agent, the wrapper reads `dependencies.skills` and sets `agent.skills` to a cached `PlatformSkills`:

- `StoredSkills` writes each stored version once to a RAM-backed cache directory (`/dev/shm/ixora-skills`, or the OS temp directory without `/dev/shm`), so agno's path-checked `get_skill_reference` works unchanged.
- `get_skill_script` refuses `execute=True`.
- agno reads `agent.skills` on every run, so the skill catalog in the system prompt and the `get_skill_instructions`, `get_skill_reference`, and `get_skill_script` tools appear on the next run with no restart.

Pins are row ids. If a pinned row is gone, the loader logs a warning and skips it; the run continues.

When agno resolves `skills` through the registry in `from_dict`, as it does `learning`, this patch can be removed.

## New versions and deletes

- A push answers with `referenced_by`: every component whose current config pins any version of the skill in that scope, with the pinned version. The CLI prints the agents still on an older version. They move only when their manifest is applied again. A by-name reference then resolves to the latest version; `{name, version}` stays pinned.
- `DELETE /skills/{name}` deletes every version in the scope the name resolves to. While any component's current config references it, it returns 409 `skill_in_use` and names the components. Apply those agents without it first.

## Routes

Every route that takes a name resolves it for the caller. `?scope=personal|instance|builtin` picks a scope; `?owner=<person>` (implies `scope=personal`) addresses that person's personal skill. `owner` with `scope=instance` or `builtin` is 422 `invalid_request`.

| Route | Behavior |
|---|---|
| `POST /skills` | Body: `{name?, files: {"SKILL.md": ..., "references/x.md": ..., "scripts/y.py": ...}, scope?: "personal" \| "instance"}` (default `personal`). Validates with agno's frontmatter rules (`agno.skills.validator`), scans for secrets, and stores the next version of the name in that scope. Idempotent by content hash: an identical bundle answers `action: "unchanged"` with the existing version. `name` is used only when the frontmatter has none. Returns 201 with `action` and `referenced_by`. Refusals: 400 `skill_invalid` (the errors joined with `; `), 400 `skill_secret_detected`, 403 `admin_required` (a member pushing `instance`), 422 `invalid_request` (`scope: "builtin"`). |
| `GET /skills?scope=&owner=` | The latest version of every skill: builtin, instance, and every person's personal ones, sorted by name, then scope (most specific first), then owner. `scope` and `owner` filter. |
| `GET /skills/{name}?scope=&owner=&version=&files=` | One version (latest by default) and `versions`, the version numbers in its scope. `files=true` adds file contents. 404 `skill_not_found`. |
| `DELETE /skills/{name}?scope=&owner=` | Deletes every version in the resolved scope. Refusals, checked in this order: 404 `skill_not_found`, 409 `skill_builtin`, 403 `admin_required` (a member deleting an instance skill), 403 `not_skill_owner` (a member deleting another member's personal skill), 409 `skill_in_use` (whoever owns the agents that pin it). |

A skill in a response is `{id, name, version, scope, owner, builtin, description, frontmatter, scripts, references, content_hash, created_at, files?}`. `owner` is the person for a personal skill and `null` otherwise; `builtin` is `scope == "builtin"`. Refusal details name the scope, for example `Skill 'ibmi' (instance) — only an admin can delete it.` or `Skill 'order-rules' (personal: alice) — only its owner or an admin can delete it.`

Members hold `skills:read`, `skills:write`, and `skills:delete`; the handlers enforce the scope rules. Files travel in the request body, so `ixora agents skills push ./my-skill` works against a remote instance.

Limits:

- At most 64 files and 1 MiB per bundle.
- Only `SKILL.md`, `references/**`, and `scripts/**` are stored. Any other path is a 400, so a stray `README.md` fails loudly.
- Paths must be relative, use `/`, and contain no `..`.
- The `SKILL.md` frontmatter uses no YAML anchors or aliases (`&name`, `*name`): a 400 `skill_invalid`.

## Storage

Table `ixora_skills` in the main database's `public` schema. `db/migrate.py:migrate_databases()` creates or upgrades it at boot (`skills.store.migrate_skills_table`), under the boot lock, and runs no DDL when the table is already current. The store the API builds for each request runs none.

| Column | Notes |
|---|---|
| `id` UUID | What an agent config references (`dependencies.skills[].id`). |
| `name`, `version` | Versions are append-only per namespace and name. |
| `scope` | `builtin`, `instance`, or `personal`. |
| `user_id` | The owner of a personal skill; `NULL` for builtin and instance skills. Unique on `(scope, COALESCE(user_id, ''), name, version)` (`uq_ixora_skills_scope_owner_name_version`). Two pushes into one namespace that race collide there, and the loser retries as the next version. |
| `pushed_by` | Who pushed an instance version. |
| `description`, `instructions` | The frontmatter description and the `SKILL.md` body. |
| `frontmatter` JSONB | License, compatibility, allowed-tools, metadata. |
| `files` JSONB | `{relative_path: text}`. |
| `content_hash` | SHA-256 over the sorted `(path, content)` pairs. |

Earlier builds had a `builtin` flag instead of `scope`, and either one owner per name or one name per owner. `migrate_skills_table` moves such a table to scopes in one transaction, deleting nothing:

1. A builtin row goes to `builtin`, a row with an owner to that owner's `personal` scope, and a row with no owner (pushed under `IXORA_AUTH=none`, where agno recorded no caller) to `instance`.
2. It drops the `builtin` column and the old indexes (`uq_ixora_skills_name_version`, `uq_ixora_skills_name_version_owner`) and creates the per-namespace one.

A second run changes nothing. A row owned by a service account (`sa:<name>`, how earlier builds recorded a service account's push) stays in that name's personal scope and is listed like any other.

Code: `skills/store.py`, `skills/router.py`, `skills/secret_scan.py`, `skills/loader.py`, `app/_agent_load.py`. Tests: `tests/unit/test_skills_parse.py`, `tests/unit/test_skills_secret_scan.py`, `tests/unit/test_skills_loader.py`, `tests/http/test_skills_router.py`, `tests/integration/test_skills_store.py`, `tests/integration/test_skills_attach.py`.
