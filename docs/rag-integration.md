# RAG Integration Documentation

This document describes the integration of iAssist_RAG's documentation retrieval capabilities into ixora.

> **Status:** The IBM i Knowledge Agent no longer wires these RAG tools — it now
> answers from the User Documents knowledge base (PgVector) and web search (see
> [`docs/agents.md`](agents.md)). The RAG pipeline below (OpenSearch, the RAG API,
> and the 10 tools in `tools/rag/`) remains in the codebase but is not consumed by
> any deployed agent.

## Overview

The RAG (Retrieval-Augmented Generation) integration adds powerful IBM i documentation search capabilities to ixora through:

1. **OpenSearch** - Vector database for storing and searching documentation embeddings
2. **RAG API** - FastAPI service for generating embeddings and performing searches
3. **10 RAG Tools** - Specialized retrieval tools for different search scenarios
4. **Knowledge Agent** - *(historical)* previously answered via these RAG tools; now uses the User Documents KB + web search

## Architecture

```
┌──────────────────────────────────────────────────────────────────┐
│                         Ixora Project                             │
├──────────────────────────────────────────────────────────────────┤
│                                                                    │
│  ┌──────────────┐         ┌────────────────────────────────┐    │
│  │  carbon-ui   │────────▶│      agentos-api               │    │
│  │  Port: 3000  │         │      Port: 8000                │    │
│  └──────────────┘         │                                │    │
│                           │  ┌──────────────────────────┐  │    │
│                           │  │  knowledge_agent.py      │  │    │
│                           │  │                          │  │    │
│                           │  │  10 Agno Tools:          │  │    │
│                           │  │  1. semantic_search      │  │    │
│                           │  │  2. search_headings      │  │    │
│                           │  │  3. get_chunk            │  │    │
│                           │  │  4. get_neighbors        │  │    │
│                           │  │  5. get_section          │  │    │
│                           │  │  6. get_outline          │  │    │
│                           │  │  7. search_in_document   │  │    │
│                           │  │  8. keyword_search       │  │    │
│                           │  │  9. hybrid_search        │  │    │
│                           │  │  10. advanced_search     │  │    │
│                           │  └───────────┬──────────────┘  │    │
│                           └──────────────┼─────────────────┘    │
│                                          │                       │
│                                          │ via RAG client        │
│                                          ▼                       │
│                                     ┌─────────────┐             │
│                                     │  rag-api    │             │
│                                     │ Port: 8003  │             │
│                                     └──────┬──────┘             │
│                                            │                     │
│                                            ▼                     │
│                                     ┌─────────────┐             │
│                                     │ opensearch  │             │
│                                     │ Port: 9200  │             │
│                                     └─────────────┘             │
│                                                                   │
│  Also running: agentos-db (5432), agentos-api (8000)            │
│  Network: agentos (all services)                                 │
│  Volumes: artifacts/index (snapshots), artifacts/models          │
└──────────────────────────────────────────────────────────────────┘
```

## Components

### 1. OpenSearch (Port 9200, 9600)

Vector database that stores IBM i documentation with embeddings for semantic search.

**Configuration:**
- Location: `services/opensearch/`
- Config: `services/opensearch/opensearch.yml`
- Restore script: `services/opensearch/restore-snapshot.sh`
- Data: `artifacts/index/` (snapshots)

**Features:**
- Single-node deployment
- kNN plugin for vector similarity search
- Snapshot/restore for easy updates
- ~118,000 document chunks indexed

### 2. RAG API (Port 8003)

FastAPI service that generates query embeddings and searches OpenSearch.

**Configuration:**
- Location: `services/rag-api/`
- Dockerfile: `services/rag-api/Dockerfile`
- Source: `services/rag-api/app/`

**Environment Variables:**
```bash
OPENSEARCH_HOST=opensearch
OPENSEARCH_PORT=9200
OPENSEARCH_INDEX=ibmi-docs
MODEL_PATH=/models/all-MiniLM-L6-v2
LOG_LEVEL=INFO
```

**Endpoints:**
- `GET /health` - Health check
- `POST /retrieve` - Semantic search
- `POST /headings` - Search headings
- `GET /chunk/{chunk_id}` - Get specific chunk
- `GET /neighbors/{chunk_id}` - Get surrounding chunks
- `GET /section/{doc_id}/{section_id}` - Get section
- `GET /outline/{doc_id}` - Get document outline
- `POST /search_in_document` - Search within document
- `POST /keyword_search` - BM25 keyword search
- `POST /hybrid_search` - Combined semantic + keyword
- `POST /advanced_search` - Custom OpenSearch queries

### 3. RAG Tools

10 specialized retrieval tools implemented as Agno tools.

**Location:** `tools/rag/`

**Tools:**

1. **semantic_search** - Natural language search using embeddings
   - Best for: Conceptual questions, "What is DB2 for i?"
   - Uses: Vector similarity (kNN)

2. **keyword_search** - BM25 full-text keyword matching
   - Best for: Exact terms, commands (e.g., "CRTJOBQ")
   - Uses: BM25 algorithm

3. **hybrid_search** - Combined semantic + keyword search
   - Best for: Balanced results with both conceptual and exact matches
   - Uses: Weighted combination of kNN + BM25

4. **search_headings** - Search document headings/TOC
   - Best for: Finding relevant sections
   - Returns: Heading text, document, section ID

5. **get_chunk** - Retrieve specific chunk by ID
   - Best for: Getting full content of a known chunk
   - Returns: Complete chunk with metadata

6. **get_neighbors** - Get surrounding chunks for context
   - Best for: Understanding context around a chunk
   - Returns: Chunks before and after target

7. **get_section** - Retrieve entire document section
   - Best for: Reading complete sections/chapters
   - Returns: All chunks in a section

8. **get_outline** - Get hierarchical table of contents
   - Best for: Understanding document structure
   - Returns: Nested heading hierarchy

9. **search_in_document** - Search within specific document
   - Best for: Targeted search in known document
   - Returns: Matches from specified document

10. **advanced_search** - Custom OpenSearch queries
    - Best for: Complex queries with full control
    - Uses: OpenSearch Mustache templates

### 4. Knowledge Agent

> **Note:** The IBM i Knowledge Agent no longer wires these RAG tools. It now
> answers from the User Documents knowledge base (PgVector) and web search — see
> [`docs/agents.md`](agents.md) for its current tools. The description below is
> retained for the RAG pipeline's history.

AI agent that *previously* used RAG tools to answer IBM i questions.

**Location:** `agents/ibmi_knowledge_agent.py`

**Features (historical):**
- Registered in AgentOS as `ibmi-knowledge-agent`
- Had access to all 10 RAG tools
- Automatically searched documentation before answering
- Cited sources with chunk IDs and document titles

**Quick Prompts (configured in app.yaml):**
- "What is Agno?"
- "How do I create my first agent?"
- "What documents are in your knowledge base?"

## Setup

### 1. Download Models

The embedding model is required for the RAG API:

```bash
./scripts/download-models.sh
```

This downloads the `sentence-transformers/all-MiniLM-L6-v2` model (~90MB) to `artifacts/models/`.

### 2. Copy Snapshots

If migrating from iAssist_RAG, copy the index snapshots:

```bash
cp -r /path/to/iAssist_RAG/artifacts/index/* artifacts/index/
```

### 3. Configure Environment

Add to your `.env` file:

```bash
# RAG API for documentation retrieval
RAG_API_URL=http://localhost:8003
RAG_API_TIMEOUT=120
```

### 4. Start Services

```bash
podman compose up opensearch rag-api -d
```

### 5. Restore Snapshot

The snapshot is automatically restored on first startup. To manually restore:

```bash
podman exec opensearch /usr/local/bin/restore-snapshot.sh
```

### 6. Verify

Check OpenSearch health:
```bash
curl http://localhost:9200/_cluster/health
```

Check RAG API health:
```bash
curl http://localhost:8003/health
```

Test retrieval:
```bash
curl -X POST http://localhost:8003/retrieve \
  -H "Content-Type: application/json" \
  -d '{"query": "What is DB2 for i?", "top_k": 3}'
```

## Usage

### Using the Knowledge Agent

The knowledge agent is automatically available in the AgentOS UI at `http://localhost:3000`.

1. Select "IBM i Knowledge Agent" from the agent dropdown
2. Ask questions about IBM i
3. The agent searches the User Documents knowledge base and the web (it no longer uses these RAG tools)
4. Responses include citations from the documents and web sources used

### Using RAG Tools Directly

You can also use RAG tools in your own agents:

```python
from tools.rag import (
    RAGAPIClient,
    set_rag_client,
    semantic_search,
    keyword_search,
)

# Initialize RAG client
rag_client = RAGAPIClient()
set_rag_client(rag_client)

# Create agent with RAG tools
agent = Agent(
    id="my-agent",
    name="My Agent",
    tools=[semantic_search, keyword_search],
    # ... other config
)

# Attach RAG client
agent.rag_client = rag_client
```

## Maintenance

### Updating Documentation

To update the IBM i documentation:

1. Generate new snapshot in iAssist_RAG
2. Copy to `artifacts/index/`
3. Restart OpenSearch:
   ```bash
   podman compose restart opensearch
   ```
4. Restore new snapshot:
   ```bash
   podman exec opensearch /usr/local/bin/restore-snapshot.sh
   ```

### Monitoring

Check OpenSearch logs:
```bash
podman logs opensearch
```

Check RAG API logs:
```bash
podman logs rag-api
```

View index statistics:
```bash
curl http://localhost:9200/ibmi-docs/_stats
```

## Troubleshooting

### OpenSearch won't start

- Check memory limits in compose.yaml
- Ensure ulimits are set correctly
- Check logs: `podman logs opensearch`

### RAG API can't connect to OpenSearch

- Verify OpenSearch is healthy: `curl http://localhost:9200/_cluster/health`
- Check network connectivity: both services should be on `agentos` network
- Verify environment variables in compose.yaml

### No search results

- Verify index exists: `curl http://localhost:9200/_cat/indices`
- Check document count: `curl http://localhost:9200/ibmi-docs/_count`
- Ensure snapshot was restored successfully

### Model not found

- Run `./scripts/download-models.sh`
- Verify model files in `artifacts/models/all-MiniLM-L6-v2/`
- Check RAG API logs for model loading errors

## Performance

### OpenSearch

- Heap size: 2GB (configurable in compose.yaml)
- Index size: ~118,000 documents
- Query latency: <100ms for semantic search
- Concurrent queries: Supports multiple simultaneous searches

### RAG API

- Model: all-MiniLM-L6-v2 (384 dimensions)
- Embedding generation: ~50ms per query
- Total query time: ~150ms (embedding + search)
- Concurrent requests: Async FastAPI handles multiple requests

## Security

### Current Configuration

- OpenSearch security plugin: **DISABLED** (for PoC)
- RAG API: No authentication
- Network: Internal `agentos` network only

### Production Recommendations

1. Enable OpenSearch security plugin
2. Add authentication to RAG API
3. Use TLS for all connections
4. Restrict network access
5. Enable audit logging

## Embedding Model: PyTorch vs ONNX

The RAG API uses `all-MiniLM-L6-v2` (384-dim) for query embeddings. Two implementations exist with identical interfaces:

| | PyTorch (`embeddings.py`) | ONNX (`embeddings_onnx.py`) |
|---|---|---|
| **Dependencies** | `torch` + `sentence-transformers` (~2GB) | `onnxruntime` + `tokenizers` (~100MB) |
| **Model size** | ~200MB (downloaded by `download-models.sh`) | ~88MB (pre-exported to `services/rag-api/model-onnx/`) |
| **Used by** | Local dev / Docker Compose (`services/rag-api/Dockerfile`) | Railway (`Dockerfile.rag`) |
| **GPU support** | Yes (CUDA) | CPU only |

### Why ONNX for Railway

Railway allocates 8GB total across all services. OpenSearch alone needs 4GB heap for the 118K-chunk knowledge base. The ONNX image (~350MB) vs PyTorch (~2GB) frees ~1.6GB of headroom for the API and MCP server.

### How the Swap Works

`Dockerfile.rag` replaces the embeddings module at build time:

```dockerfile
# Install ONNX deps (not PyTorch)
COPY services/rag-api/requirements-railway.txt .
RUN pip install -r requirements-railway.txt

# Bake in the pre-exported ONNX model
COPY services/rag-api/model-onnx /models/all-MiniLM-L6-v2

# Swap the embeddings implementation
COPY services/rag-api/app/embeddings_onnx.py ./app/embeddings.py
```

No code changes needed — `main.py` imports `from .embeddings import ...` and gets the ONNX version.

### Exporting the ONNX Model

The ONNX model files are **not** generated automatically. If you need to re-export (e.g., after changing the embedding model):

```bash
# Install export dependencies (one-time)
uv pip install optimum[exporters] sentence-transformers

# Export to ONNX format
uv run python scripts/export_onnx_model.py

# Or with custom model/output
uv run python scripts/export_onnx_model.py \
    --model sentence-transformers/all-MiniLM-L6-v2 \
    --output services/rag-api/model-onnx
```

This uses HuggingFace `optimum` to convert the PyTorch model to ONNX. The output directory (`services/rag-api/model-onnx/`) is gitignored since the model binary is 88MB. It must be present locally before building `Dockerfile.rag`.

### When to Re-export

- **Changing the embedding model**: If you switch from `all-MiniLM-L6-v2` to another model, re-run the export script and update `DIMENSION` constants in both `embeddings_onnx.py` and the OpenSearch index mapping.
- **Upgrading model version**: If the upstream model releases a new version.
- **Never needed for normal development**: The ONNX model is only used for Railway. Local dev uses PyTorch directly.

## References

- [OpenSearch Documentation](https://opensearch.org/docs/latest/)
- [Sentence Transformers](https://www.sbert.net/)
- [Agno Framework](https://docs.agno.com/)
- [FastAPI](https://fastapi.tiangolo.com/)