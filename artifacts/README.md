# artifacts

Large files for the optional `rag` compose profile (`docker compose --profile rag up -d`). Git ignores `artifacts/models/`, `artifacts/index/`, and `artifacts/*.jsonl`. Download them before you start the `rag` profile; the core stack does not need them.

| Directory | Contents | Used by | Download |
|---|---|---|---|
| `models/` | Embedding model `sentence-transformers/all-MiniLM-L6-v2`, in `models/all-MiniLM-L6-v2/` | `rag-api`, mounted read-only at `/models` | `./scripts/download-models.sh` |
| `index/` | OpenSearch snapshot of the IBM i documentation, `kb-2026-02.tar.gz` | `opensearch` and `opensearch-init`, mounted at `/usr/share/opensearch/snapshots`. `opensearch-init` extracts the archive once and restores the snapshot. | `./scripts/download-kb.sh` |

## Embedding model

```bash
./scripts/download-models.sh
```

- Needs `python3`. Installs `sentence-transformers` and `torch` with `pip3` when they are missing.
- Asks before it replaces an existing download.
- The model has 384-dimension embeddings and a 256-token maximum sequence length. It is about 90 MB.

## Knowledge base snapshot

```bash
./scripts/download-kb.sh
```

- Downloads `kb-2026-02.tar.gz` (about 917 MB) from IBM Box into `artifacts/index/`. Set `KB_URL` to download from another location.
- The snapshot holds about 118,000 pre-embedded chunks of IBM i documentation.

No deployed agent calls the RAG service today. See [`docs/rag-integration.md`](../docs/rag-integration.md) for the pipeline and its status.
