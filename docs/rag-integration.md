# RAG Pipeline (OpenSearch)

**Status: no deployed agent uses this pipeline.** The IBM i Knowledge Agent answers from the User Documents knowledge base and web search ([agents.md](agents.md), [knowledge.md](knowledge.md)). The pipeline stays in the tree: an OpenSearch index of IBM i documentation, a RAG API in front of it, and 10 agno tools in `tools/rag/` that any agent can use.

## Components

| Component | Code | Compose service | Host port |
|---|---|---|---|
| OpenSearch 2.12, single node, kNN plugin | `services/opensearch/` | `opensearch` | 9200, 9600 |
| Snapshot restore (runs once, then exits) | `services/opensearch/restore-snapshot.sh` | `opensearch-init` | none |
| RAG API (FastAPI): embeds queries, searches OpenSearch | `services/rag-api/` | `rag-api` | 8003 (container port 8000) |
| RAG tools and client | `tools/rag/` | none (import into an agent) | none |

All three services are in the compose `rag` profile. `agentos-api` reaches the RAG API at `RAG_API_URL` (default `http://rag-api:8000`) with a `RAG_API_TIMEOUT` of 30 seconds by default.

```text
agent with RAG tools ──► rag-api :8000 ──► opensearch :9200 (index ibmi-docs)
  (tools/rag/)            (all-MiniLM-L6-v2 query embeddings)
```

## Set up

1. Download the embedding model (`sentence-transformers/all-MiniLM-L6-v2`, about 90 MB) to `artifacts/models/`:

   ```bash
   ./scripts/download-models.sh
   ```

2. Download the index snapshot to `artifacts/index/kb-2026-02.tar.gz` (set `KB_URL` to use another source):

   ```bash
   ./scripts/download-kb.sh
   ```

3. Start the profile. `opensearch-init` extracts the archive if needed and restores the snapshot into index `ibmi-docs`:

   ```bash
   docker compose --profile rag up -d
   ```

4. Verify:

   ```bash
   curl http://localhost:9200/_cluster/health
   curl http://localhost:8003/health
   curl -X POST http://localhost:8003/retrieve \
     -H 'Content-Type: application/json' \
     -d '{"query": "What is DB2 for i?", "top_k": 3}'
   ```

## Tools and endpoints

| Tool | RAG API endpoint | Use for |
|---|---|---|
| `semantic_search` | `POST /retrieve` | Conceptual questions (vector similarity) |
| `keyword_search` | `POST /search/keyword` | Exact terms and commands, such as `CRTJOBQ` (BM25) |
| `hybrid_search` | `POST /search/hybrid` | Both at once |
| `search_headings` | `POST /headings` | Finding the right section by heading |
| `get_chunk` | `GET /chunk/{chunk_id}` | One chunk in full |
| `get_neighbors` | `GET /chunk/{chunk_id}/neighbors` | The chunks around one chunk |
| `get_section` | `GET /document/{doc_id}/section/{section_id}` | A whole section |
| `get_outline` | `GET /document/{doc_id}/outline` | A document's heading tree |
| `search_in_document` | `POST /document/{doc_id}/search` | Search within one document |
| `advanced_search` | `POST /search/advanced` | Custom OpenSearch queries |

The API also serves `GET /health` and `GET /` (links to the rest).

## Use the tools in an agent

Each tool uses the agent's `rag_client` attribute, or the client set with `set_rag_client()`:

```python
from agno.agent import Agent

from tools.rag import RAGAPIClient, keyword_search, semantic_search, set_rag_client

set_rag_client(RAGAPIClient())  # base URL from RAG_API_URL

agent = Agent(
    id="my-agent",
    name="My Agent",
    tools=[semantic_search, keyword_search],
)
```

## Operate

Update the index:

1. Copy the new snapshot archive to `artifacts/index/`.
2. `docker compose restart opensearch`
3. `docker compose exec opensearch /usr/local/bin/restore-snapshot.sh`

Inspect:

```bash
docker compose logs opensearch
docker compose logs rag-api
curl http://localhost:9200/_cat/indices
curl http://localhost:9200/ibmi-docs/_count
```

Troubleshoot:

- **OpenSearch does not start:** check memory. The compose file sets a 1 GB heap (`OPENSEARCH_JAVA_OPTS`), `memlock` and `nofile` ulimits.
- **The RAG API cannot reach OpenSearch:** check `/_cluster/health`; both services must be on the `agentos` network.
- **No results:** check that `ibmi-docs` exists and has documents, and that `opensearch-init` finished without error.
- **Model not found:** run `./scripts/download-models.sh` and check `artifacts/models/all-MiniLM-L6-v2/`.

## Security

- The OpenSearch security plugin is disabled (`DISABLE_SECURITY_PLUGIN=true`).
- The RAG API has no authentication.
- Compose publishes ports 9200, 9600, and 8003 on the host. Remove those mappings, enable the security plugin, add authentication, and use TLS before exposing the host.

## Embedding model: PyTorch and ONNX

The RAG API embeds queries with `all-MiniLM-L6-v2` (384 dimensions). Two implementations share one interface:

| | PyTorch (`app/embeddings.py`) | ONNX (`app/embeddings_onnx.py`) |
|---|---|---|
| Dependencies | `torch`, `sentence-transformers` (`requirements.txt`) | `onnxruntime`, `tokenizers` (`requirements-railway.txt`) |
| Model files | `artifacts/models/`, from `download-models.sh` | `services/rag-api/model-onnx/`, baked into the image |
| Image | `services/rag-api/Dockerfile` (Docker Compose) | `Dockerfile.rag` (Railway, internal testing only) |

`Dockerfile.rag` copies `embeddings_onnx.py` over `app/embeddings.py`, so `main.py` imports the ONNX version unchanged. The ONNX image is much smaller, which leaves memory for OpenSearch on Railway.

The ONNX model is not generated automatically, and `services/rag-api/model-onnx/` is gitignored. Export it before building `Dockerfile.rag`:

```bash
uv pip install 'optimum[exporters]' sentence-transformers
uv run python scripts/export_onnx_model.py \
    --model sentence-transformers/all-MiniLM-L6-v2 \
    --output services/rag-api/model-onnx
```

Re-export after changing the embedding model, and update `embedding_dimension` in `services/rag-api/app/config.py` and the OpenSearch index mapping to match.
