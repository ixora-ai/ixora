# Knowledge Bases

Ixora serves three knowledge bases. This page covers the curated security base and the User Documents base. The learned-knowledge base belongs to the learning system; see [learning.md](learning.md).

| Display name | Pack id | Vector table | Contents | Searched by |
|---|---|---|---|---|
| IBM i Learned Knowledge | `ibmi-knowledge` | `ibmi_learned_knowledge` | Insights agents save | every agent, through `search_learnings` |
| IBM i Security Knowledge | `security-knowledge` | `security_knowledge` | Curated security JSON once loaded, plus findings from `save_finding` | Security Agent |
| User Documents | `user-knowledge` | `user_knowledge` | Uploaded documents; ships empty | Knowledge Agent |

All three are declared in the `ibmi-core` pack and built by `knowledge/factory.py:create_knowledge()`:

- PgVector with hybrid search (semantic plus keyword).
- A contents table named `<vector table>_contents`.
- Embeddings from `agents.base.get_embedder()`, set by `IXORA_EMBEDDING_MODEL` (see [Embedding model](#embedding-model)).

The **display name** is how a manifest attaches a base (`knowledge: User Documents`) and what `ixora knowledge bases` prints.

## Embedding model

Each knowledge base has its own `PgVector` and its own embedder, and a table is always searched with the embedder that built it. The built-in bases all use `IXORA_EMBEDDING_MODEL` (`provider:model`, default `openai:text-embedding-3-small`). The providers and their credentials are listed in [config.md](config.md#embedding-model).

`create_knowledge(name, table_name, embedder=...)` takes an embedder or a `provider:model` string, so knowledge bases with different embedders work side by side. `get_embedder(model)` builds one embedder from a model string and gives it the model's real dimensions.

### Switching embedders

Vectors from one model are useless to another, and a table of other dimensions refuses every insert. `ixora.knowledge_embedders` records the embedder (`provider:model`) and dimensions that built each vector table. At boot (`knowledge/embedding_guard.py`), for each knowledge base:

- No table yet: the current embedder is recorded; it builds the table on the first upload.
- An empty table: when its dimensions differ, it is dropped and created again; the current embedder is recorded.
- A table with rows: when the recorded embedder or the table's dimensions differ, the boot logs `Knowledge base 'X' was built with Y, and the embedder is now Z: re-ingest it.` Nothing is re-embedded.

To re-ingest a knowledge base, delete its content (`ixora knowledge delete-all --knowledge-id <id>`), restart, and upload it again. Delete the content before you change the setting to need one restart only.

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

## Add a knowledge base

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
4. Attach it to agents: `Agent(..., knowledge=my_knowledge, search_knowledge=True)`, or `knowledge: <display name>` in a manifest.
5. Load it: `uv run python -m knowledge.<domain>.scripts.load_knowledge --recreate`.
