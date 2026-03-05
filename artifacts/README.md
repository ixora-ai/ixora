# Artifacts Directory

This directory contains large binary files that are excluded from git:

## Models (`models/`)

Contains embedding models for the RAG API service.

### Download Models

Run the download script to fetch the embedding model:

```bash
./scripts/download-models.sh
```

This will download the `sentence-transformers/all-MiniLM-L6-v2` model to `artifacts/models/all-MiniLM-L6-v2/`.

**Model Details:**
- Name: all-MiniLM-L6-v2
- Embedding Dimension: 384
- Max Sequence Length: 256
- Size: ~90MB

## Index Snapshots (`index/`)

Contains OpenSearch index snapshots with IBM i documentation.

### Obtaining Snapshots

Download the snapshot from the GitHub Release:

```bash
./scripts/download-kb.sh
```

This fetches `kb-2026-02.tar.gz` (~917 MB) from the `kb-2026-02` release.

**Snapshot Contents:**
- Pre-indexed IBM i documentation
- ~118,000 document chunks
- Includes embeddings for semantic search

## Note

These directories are excluded from git via `.gitignore` due to their large size. Make sure to download these files before running the services.