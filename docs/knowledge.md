# Knowledge Bases

Ixora serves three built-in knowledge bases, plus the ones people create at run time ([Created knowledge bases](#created-knowledge-bases)). This page covers both, the curated security base, and the User Documents base. The learned-knowledge base belongs to the learning system; see [learning.md](learning.md).

| Display name | Pack id | Vector table | Contents | Searched by |
|---|---|---|---|---|
| IBM i Learned Knowledge | `ibmi-knowledge` | `ibmi_learned_knowledge` | Insights agents save | every agent, through `search_learnings` |
| IBM i Security Knowledge | `security-knowledge` | `security_knowledge` | Curated security JSON once loaded, plus findings from `save_finding` | Security Agent |
| User Documents | `user-knowledge` | `user_knowledge` | Uploaded documents; ships empty | Knowledge Agent |

All three are declared in the `ibmi-core` pack and built by `knowledge/factory.py:create_knowledge()`:

- PgVector with hybrid search (semantic plus keyword).
- A contents table named `<vector table>_contents`.
- Embeddings from `agents.base.get_embedder()`, set by `IXORA_EMBEDDING_MODEL` (see [Embedding model](#embedding-model)).

A manifest attaches a base by its display name or its id, the pack id here (`knowledge: User Documents` or `knowledge: user-knowledge`). `ixora knowledge bases` prints both.

## Created knowledge bases

Anyone signed in creates a knowledge base, with its own embedder, through `POST /knowledge-bases` (`ixora knowledge create`). It is usable at once: no restart.

| Route | Scope | Does |
|---|---|---|
| `GET /knowledge-bases` | `knowledge:read` | Lists built-in and created knowledge bases with embedder, dimensions, creator and document count |
| `GET /knowledge-bases/{id}` | `knowledge:read` | One, plus the agents and teams that use it |
| `POST /knowledge-bases` | `knowledge:write` | `{name, description?, embedder?}`. Embeds one test string to check the embedder and find its dimensions |
| `PATCH /knowledge-bases/{id}` | `knowledge:write` | `{name?, description?}`. The id stays |
| `POST /knowledge-bases/{id}/embedder` | `knowledge:write` | `{embedder}`. Re-embeds every chunk, answers with `reembedded` |
| `DELETE /knowledge-bases/{id}` | `knowledge:delete` | Drops both tables, answers with the agents that used it |

`{id}` takes the id, the display name in any case, or agno's `knowledge_id`. The service is `knowledge/bases.py`; the routes are `knowledge/router.py`. Refusals: `invalid_knowledge_base` and `invalid_embedder` (422), `embedder_unreachable` (400), `knowledge_base_not_found` (404), and `knowledge_base_name_taken`, `knowledge_base_limit`, `knowledge_base_builtin` and `knowledge_base_busy` (409).

**Storage.** `ixora.knowledge_bases` holds one row per created base: id, display name, description, creator, embedder, dimensions, and its vector table, `ai.kb_<12 hex>`. The contents table is `kb_<12 hex>_contents`. The embedder is also recorded in `ixora.knowledge_embedders`, so the [boot guard](#switching-embedders) covers created bases too.

**Names.** The id is a slug of the first display name (`Field Notes` becomes `field-notes`) and never changes. agno knows the base by that id: agno's `knowledge_id` hash and its content `linked_to` filter both come from the name, so a rename changes only the display name ixora keeps. Display names and ids are unique, ignoring case, across built-in and created bases.

**Registration.** At boot, `registry/databases.py:knowledge_entries()` adds the created bases to the registry, the boot guard and the AgentOS. A create appends the new `Knowledge` to the running AgentOS's `knowledge_instances` list in place, and adds it to the registry, so agno's `/knowledge/*` routes, `/config` and manifest `knowledge:` see it at once. `remove` takes it out the same way. agno's `resync()` would also work, but it rebinds the list and leaves the knowledge URL guard on the old one. The live state is kept per process, which matches the single uvicorn worker. A row whose embedder cannot be built at boot (its provider was removed) is logged, listed as `available: false`, and skipped until `set-embedder` or a restart fixes it.

**Sharing.** Every created base is shared. Search and the content list ignore the caller's user id (`SharedKnowledge`), so everyone finds every upload. Reading one content row by id, changing it and deleting it stay scoped to the caller, as in the built-in bases. Uploads go through agno's `/knowledge/content` with the base's `knowledge_id`, so the knowledge URL guard and its limits apply unchanged. Removing the person who created a base keeps the base and clears its `created_by`; their uploads in it are removed with their other data.

**Change the embedder.** `set-embedder` checks the new embedder with one test string, then embeds every stored chunk again from its `content` column. Nothing is uploaded again. It computes every vector first. Then, in one transaction, it locks the vector table, embeds any chunk added meanwhile, changes the column to the new dimensions, and writes the vectors. Any failure changes nothing. A second change of the same base while one runs is refused (`knowledge_base_busy`).

**Remove.** `remove` takes the base out of the AgentOS and the registry, drops its vector and contents tables, and deletes its rows. Agents whose stored config names it fail on their next run with agno's `references knowledge '<id>' which was not found in the registry`. The response lists them.

**Built-ins.** The three built-in bases are listed with their embedder (`IXORA_EMBEDDING_MODEL`), but `PATCH`, `set-embedder` and `DELETE` refuse them (`knowledge_base_builtin`). They are built when their pack module is imported, before the schema sync, so an override stored in the database could not reach them reliably.

**Limits.** Module constants in `knowledge/bases.py`: 50 created bases per instance (`MAX_KNOWLEDGE_BASES`), 10 per person (`MAX_PER_PERSON`), 64 characters for a name, 500 for a description.

## Embedding model

Each knowledge base has its own `PgVector` and its own embedder, and a table is always searched with the embedder that built it. The built-in bases all use `IXORA_EMBEDDING_MODEL` (`provider:model`, default `openai:text-embedding-3-small`). The providers and their credentials are listed in [config.md](config.md#embedding-model).

`create_knowledge(name, table_name, embedder=...)` takes an embedder or a `provider:model` string, so knowledge bases with different embedders work side by side. `get_embedder(model)` builds one embedder from a model string and gives it the model's real dimensions.

### Switching embedders

Vectors from one model are useless to another, and a table of other dimensions refuses every insert. `ixora.knowledge_embedders` records the embedder (`provider:model`) and dimensions that built each vector table. At boot (`knowledge/embedding_guard.py`), for each knowledge base:

- No table yet: the current embedder is recorded; it builds the table on the first upload.
- An empty table: when its dimensions differ, it is dropped and created again; the current embedder is recorded.
- A table with rows: when the recorded embedder or the table's dimensions differ, the boot logs `Knowledge base 'X' was built with Y, and the embedder is now Z: re-ingest it.` Nothing is re-embedded.

For a created knowledge base, run `ixora knowledge set-embedder <id> <provider:model>` instead: it re-embeds the stored chunks. To re-ingest a built-in knowledge base, delete its content (`ixora knowledge delete-all --knowledge-id <id>`), restart, and upload it again. Delete the content before you change the setting to need one restart only.

## How agents search

`search_knowledge=True` gives an agent a `search_knowledge_base` tool. The model calls it during a run; nothing is added to the prompt automatically.

With `IXORA_AUTH=token`, user isolation is on. A search carries the caller's user id and matches the caller's own rows plus shared rows (`user_id IS NULL`). Content from the security loader and uploads by an admin are shared. A finding from `save_finding` is stored under the id of the user whose run saved it, so only that user's searches find it.

## IBM i Security Knowledge

Instance: `knowledge/security/knowledge_base.py` → `security_knowledge`.

```text
knowledge/security/
├── knowledge_base.py     # security_knowledge
├── paths.py              # KNOWLEDGE_DIR and subdirectories
├── scripts/
│   └── load_knowledge.py # loader CLI
├── knowledge/            # source JSON, loaded into the vector table
│   ├── attack_vectors/   # 12 files, one per attack vector
│   ├── rules/            # compliance, IBM i security concepts, severity
│   └── services/         # audit journal, security, and supporting SQL services
├── context/              # the same JSON as prompt strings (not loaded)
└── tools/                # introspect_security, save_finding
```

The source JSON reaches agents two ways:

1. **Vector search.** After the loader runs, the Security Agent retrieves entries with `search_knowledge_base`. Without the loader, the base holds only saved findings. The agent still works: its severity criteria are in its mission file and skills.
2. **Prompt string.** `context/security_model.py` builds `SECURITY_MODEL_STR`. Only the undeployed Security Assessment workflow uses it.

## User Documents

Instance: `knowledge/user/knowledge_base.py` → `user_knowledge`.

The base ships empty. There is no seed script; its tables are created on the first upload. The IBM i Knowledge Agent searches it. To give a manifest agent access, set `knowledge: User Documents`.

Uploading needs the `knowledge:write` scope, which members and admins hold. A member's upload is theirs: their searches, and their agents' runs, find it along with the shared content, and only they or an admin change or delete it. An admin's upload is shared, so every user's search finds it.

The API fetches a URL upload (the `url` field, one URL or a JSON list) itself, and fetches it again on `POST /knowledge/content/{id}/refresh`. For a member, every such URL must be `https` and resolve only to public addresses, never this stack's services; otherwise the request is refused with `400 knowledge_url_refused` (`knowledge/guard.py`). Admins are not restricted. Under `IXORA_AUTH=none` every caller is the local admin, scheduled runs included. In token mode agno refuses a scheduled upload or refresh before this check runs: the scheduler's token holds no `knowledge:write`.

For a member, the API reads that one URL through agno's pinned fetch: it resolves the name once, connects only to a public address it found, and follows a redirect only on the same scheme, host and port, checking each hop again. A web page is read alone, never crawled, and a sitemap's or an `llms.txt`'s links are not followed. The row fails on a port other than 443, a compressed response, a file over 32 MiB or a page over 4 MiB, or after 30 seconds. For a URL, a member's `reader_id` can only name a parser (`pdf`, `csv`, `excel`, `field_labeled_csv`, `docx`, `pptx`, `json`, `markdown`, `text`), and a member cannot refresh a URL row: agno refreshes one by running the crawl, sitemap or `llms.txt` reader that built it again. Both are refused with `400 knowledge_url_refused`.

agno keeps where a row came from under the reserved `_agno` metadata key, and a refresh reads it again. A member cannot write that key: an upload or `PATCH /knowledge/content/{id}` whose `metadata` holds an `_agno` object is refused with `400 knowledge_metadata_refused`. A member also cannot refresh a row whose source is a path on the server (`400 knowledge_url_refused`).

```bash
ixora knowledge bases                                   # ID, NAME, DB, TABLE
ixora knowledge upload ./onboarding.pdf --name 'Onboarding Guide' --knowledge-id <id>
ixora knowledge status <content_id>                     # processing status
```

With more than one knowledge base, `upload` needs `--knowledge-id` (the `ID` from `ixora knowledge bases`) or `--db-id`. Without one, the API answers 400 and lists the available ids.

## Load the security knowledge

The API never loads the JSON on startup. Run the loader yourself.

Local development (Postgres running):

```bash
uv run python -m knowledge.security.scripts.load_knowledge             # upsert
uv run python -m knowledge.security.scripts.load_knowledge --recreate  # drop the vector table, then reload
```

Docker Compose (stack running):

```bash
docker compose exec agentos-api python -m knowledge.security.scripts.load_knowledge --recreate
```

Railway (internal testing only): `railway run -s ixora python -m knowledge.security.scripts.load_knowledge --recreate`. See [railway.md](railway.md).

Reload after:

- Changing files in `knowledge/security/knowledge/`.
- Changing the embedding model (the vector dimensions change).
- Recreating the Postgres database, or first deploying to a new one.

You do not need to reload after restarting the API or changing agent instructions.

`--recreate` drops `security_knowledge` and with it every finding `save_finding` stored.

### How the loader works

`knowledge/loader.py:load_knowledge_dir(knowledge, knowledge_dir, recreate=False, prefix="")`:

1. With `recreate`, drop and recreate the vector table.
2. For each subdirectory of `knowledge_dir`, call `knowledge.insert(name=f"{prefix}{subdir}", path=subdir)`.

The security loader passes `prefix="security-"`, so the batches are `security-attack_vectors`, `security-rules`, and `security-services`.

## Upgrading a database from agno 2.x

agno 3.0's per-user isolation needs a `user_id` column on each vector table. PgVector adds it only to a table it creates, and a search that carries a user id against a table without it raises `ValueError`. `db/migrate.py:migrate_databases()` adds the column and its index to every knowledge base's vector table at boot (see [architecture.md](architecture.md#boot-migration)). Existing rows keep `user_id IS NULL`, so they stay shared. Reloading is not the fix: `--recreate` rebuilds only `security_knowledge`.

## Add a built-in knowledge base

A knowledge base that people fill at run time needs no code: create it with `ixora knowledge create` ([Created knowledge bases](#created-knowledge-bases)). Add one in code only when it ships with curated content and a loader.

1. Create the domain:

   ```text
   knowledge/<domain>/
   ├── knowledge_base.py      # create_knowledge(name=..., table_name=...)
   ├── paths.py               # KNOWLEDGE_DIR
   ├── scripts/
   │   └── load_knowledge.py  # copy from knowledge/security/scripts/
   └── knowledge/
       └── <category>/        # JSON or text files
   ```

2. Add a `knowledge(...)` entry to a pack in `app/packs/catalog/`, copying an existing one, and run `make manifest`.
3. Add the instance to `registry/databases.py:create_knowledge_entries()`. The registry resolves manifest `knowledge:` names from that list, and the boot migration walks it.
4. Attach it to agents: `Agent(..., knowledge=my_knowledge, search_knowledge=True)`, or `knowledge: <display name or id>` in a manifest.
5. Load it: `uv run python -m knowledge.<domain>.scripts.load_knowledge --recreate`.
