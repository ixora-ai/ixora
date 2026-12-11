# File systems

A manifest agent can keep files across runs. The `filesystem` key in its manifest gives it two kinds of files, and either can be turned on without the other:

- **The Company files** are the shared tree that Company OS keeps for the whole instance (agno's `CompanyFileTools`). Every agent that turns them on reads the same pages.
- **A store** is an agno `FileSystem` that holds the agent's own files. It belongs to the agent, to each user of the agent, or to every agent that names the same shared store.

The files live in the instance database (`fs.agno_fs`). Code: `filesystems/` (`attach.py` builds the tools, `stores.py` holds shared-store ownership, `router.py` serves `/file-stores`, `views.py` shapes the responses). Table: `ixora.file_stores`. Tests: `tests/unit/test_filesystems_attach.py`, `tests/http/test_file_stores_router.py`, `tests/integration/test_manifest_apply.py`.

## Memory, a store, or the Company files

An agent has three places to keep what it learns, and each answers a different question.

| Use | When the agent needs to | Example |
|---|---|---|
| Memory (`learning: true`) | Recall facts about a person or a task without being told where to look. The model decides what to save, and agno retrieves it into the next run | "This user wants results in CSV" |
| A store (`filesystem.store`) | Keep working files of its own that it reads and writes by path: snapshots, drafts, findings, a checklist it updates | `snapshots/2026-12-04.json`, `findings.md` |
| The Company files (`filesystem.company`) | Read, or publish to, the pages that every agent and person on the instance shares | A runbook page, a published report |

Choose a store with `scope: shared` when two agents hand work to each other through files, for example one agent that collects performance snapshots and another that reads them to write a weekly report.

## The manifest key

A manifest agent has file systems by default. A manifest that leaves `filesystem` out runs as if it wrote:

```yaml
filesystem:
  company: read_write
  store: {scope: shared, name: notes}
```

Each opt-out is one line. `company: read` or `company: none` narrows the Company files, and `store: none` (or `store: null`) leaves the store off. A written store replaces the default one:

```yaml
filesystem:
  company: read                 # read_write (default), read or none
  store:
    scope: shared               # agent, user or shared
    name: acmedev-perf          # shared only
    access: read_write          # read or read_write (default)
```

An agent holds at most one store. `agents diff` and `GET /agents/{id}/runtime` show the effective setting, defaults included.

### Stores

| `scope` | agno namespace | Whose files they are |
|---|---|---|
| `agent` | `agent/<agent id>` | The agent's. Every run of the agent, for every user, reads and writes the same files |
| `user` | `agent/<agent id>/<user>` | Each user's. A run reads and writes only the files of the user it runs for, and a run with no user (a schedule with no owner) is refused when it touches the store |
| `shared` | `shared/<name>` | Every agent that names the store. A name is a lower-case letter or digit, then up to 62 lower-case letters, digits, `_` or `-` |

`access: read_write` gives the agent agno's default file tools and `check_lines`: `read_file`, `write_file`, `append_file`, `replace_lines`, `check_lines`, `list_files`, `search_content` and `move_file`. `access: read` gives `read_file`, `list_files` and `search_content`. No agent gets `delete_file`.

A store's tools take names that a toolkit could also offer, and agno keeps only the first tool registered under a name. Apply therefore refuses a toolkit reference whose `include_tools` names one of agno's file tools when the manifest writes a store. When the store is the default one, apply leaves the store off instead and warns.

### The Company files

`company: read` gives `list_company_files`, `read_company_file` and `search_company_files`. `company: read_write` adds `write_company_file` and `save_company_page`, and `save_company_page` pauses the run for the user to confirm. `wiki/`, `wiki/rules.md` included, changes only through `save_company_page`; a Goal's folder holds its `status.md` and what agents found. The Company files need `IXORA_COMPANY` on. While it is off, the agent loads without these tools, and apply warns when the manifest wrote `company`.

The `company` key (the Company tools for Goals, Projects and Tasks) is separate from `filesystem.company`, and each can be on without the other.

## Shared stores

### The notes store

`notes` is the shared store that every manifest agent attaches by default. The instance owns it: boot creates it in `ixora.file_stores` with no owner, open (`filesystems.stores.ensure_reserved`, called from `db/migrate.py`). An apply never records an owner for it, and nobody, an admin included, can make it private: `PUT /file-stores/notes` answers `403 file_store_reserved`. Every agent that keeps the default reads and writes the same files, so an agent that needs files of its own writes `store: {scope: agent}`, and files that must stay with one owner go in another shared store, which that owner can make private.

### Ownership

The first apply of an agent that names a shared store records the store in `ixora.file_stores`, with that agent's owner as the store's owner. A diff records nothing.

A store is open by default, so any agent may attach it. Its owner or an admin can make it private, and then only the owner's agents attach it:

| Who attaches a private store | What happens |
|---|---|
| An agent of the store's owner | It attaches as usual |
| Another owner's agent, at `agents diff` or `agents apply` | Refused with `403 file_store_private` |
| Another owner's agent applied while the store was open | The agent loads without the store, from its next run, and the API logs a warning |

Making a store private changes who may attach it. It does not change who may read its files, which follows agent read access (see below).

## Browsing files

agno's `/filesystem` routes browse the files of every agent the caller may read, and the Company files: `GET /filesystem/namespaces`, `/files`, `/entries`, `/content` and `/search`. `CallerMiddleware` asks `agents:read` for them, which every member holds, and agno then filters what it returns:

- an agent's store appears only to a caller who may read the agent;
- a user store shows each caller their own files;
- the Company files need agno's `wiki:read`, and the Task files `tasks:read` as well.

The routes are read-only. `ixora filesystems` in the CLI drives them.

## Routes

| Route | Scope | What it does |
|---|---|---|
| `GET /file-stores` | `agents:read` | Every shared store with its owner, whether it is private, and the agents the caller may see that attach it |
| `GET /file-stores/{name}` | `agents:read` | One store; `404 file_store_not_found` for a name no agent was applied with |
| `PUT /file-stores/{name}` | `components:write` | `{"private": true}` or `{"private": false}`, by the store's owner or an admin; `403 not_file_store_owner` for anyone else, and `403 file_store_reserved` for `notes` |

`GET /agents/{id}/runtime` carries the agent's setting under `filesystem`, and `ixora agents get --json` prints it under `runtime`:

```json
"filesystem": {
  "company": "read",
  "store": {
    "scope": "shared",
    "name": "acmedev-perf",
    "namespace": "shared/acmedev-perf",
    "access": "read_write",
    "owner": "devuser",
    "private": false,
    "agents": [
      {"id": "perf-watch", "access": "read_write"},
      {"id": "perf-report", "access": "read"}
    ]
  }
}
```

## How it works

Apply compiles the key into `dependencies.filesystem` of the stored config. The agent's config never carries agno's own `filesystem` key, which stays refused for every stored component ([agent-builder.md](agent-builder.md#ownership-versions-and-wiring)), because a stored `filesystem` could name files on the API host. When agno builds a manifest agent, the load hook (`app/_agent_load.py`) reads `dependencies.filesystem` and attaches the tools that `filesystems.attach.file_tools` builds, on the instance database. A failure there is logged and the agent loads without the tools.

`filesystem` is part of the agent's surface. A change to it is a surface change in `agents diff` and `agents apply`, as a change of tools is.

agno writes the files through the database engine directly, so `db.redacted` does not mask them ([architecture.md](architecture.md#redaction)).
