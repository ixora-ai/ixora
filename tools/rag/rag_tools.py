"""
Retrieval Tools for IBM i Knowledge Assistant
All 10 tools that interact with RAG API
"""

from typing import Optional, Dict, Any, List
import logging

logger = logging.getLogger(__name__)


_default_rag_client = None


def set_rag_client(rag_client: object) -> None:
    """Set a default RAG client fallback for tool execution contexts."""
    global _default_rag_client
    _default_rag_client = rag_client


def _get_rag_client(agent: Optional[object]) -> Optional[object]:
    """Get RAG client from agent first, then fallback to configured default."""
    client = getattr(agent, "rag_client", None) if agent else None
    if client:
        return client
    return _default_rag_client


async def semantic_search(
    query: str,
    top_k: int = 5,
    agent: Optional[object] = None
) -> str:
    """
    Search IBM i documentation using natural language. Returns the most relevant chunks based on semantic similarity.
    
    Args:
        query: Natural language question or search query
        top_k: Number of results to return (default: 5, max: 20)
        agent: Agent instance (injected automatically by Agno)
        
    Returns:
        Formatted search results with relevance scores
    """
    try:
        # Get RAG client from agent
        rag_client = _get_rag_client(agent)
        if not rag_client:
            return "Error: RAG client not available"
        
        # Validate top_k
        top_k = min(max(1, top_k), 20)
        
        # Call RAG API
        result = await rag_client.semantic_search(query, top_k)
        
        # Format results - return as simple string
        if not result.get("results"):
            return "No results found for query: " + query
        
        parts = [f"Found {result['total_results']} results for: {query}"]
        
        for i, chunk in enumerate(result["results"], 1):
            parts.append(f"\nResult {i} (Score: {chunk['score']:.3f}):")
            parts.append(f"Source: {chunk['metadata'].get('title', 'Unknown')}")
            if chunk['metadata'].get('heading_path'):
                parts.append(f"Section: {' > '.join(chunk['metadata']['heading_path'])}")
            parts.append(f"Content: {chunk['text'][:500]}")
            parts.append(f"Chunk ID: {chunk['chunk_id']}")
        
        return "\n".join(parts)
        
    except Exception as e:
        logger.error(f"Semantic search failed: {str(e)}")
        return f"Error performing semantic search: {str(e)}"


async def search_headings(
    query: str,
    top_k: int = 5,
    agent: Optional[object] = None
) -> str:
    """
    Search document headings/TOC
    
    Args:
        query: Search query for headings
        top_k: Number of results to return
        agent: Agent instance (injected automatically by Agno)
        
    Returns:
        Formatted heading results
    """
    try:
        rag_client = _get_rag_client(agent)
        if not rag_client:
            return "Error: RAG client not available"
        
        result = await rag_client.search_headings(query, top_k)
        
        if not result.get("results"):
            return f"No headings found for: {query}"
        
        formatted = f"Found {result['total_results']} headings for: {query}\n\n"
        
        for i, heading in enumerate(result["results"], 1):
            formatted += f"{i}. {heading['heading_text']}\n"
            formatted += f"   Document: {heading['doc_id']}\n"
            formatted += f"   Section ID: {heading['section_id']}\n"
            formatted += f"   Level: {heading['level']}\n"
            formatted += f"   Score: {heading['score']:.3f}\n\n"
        
        return formatted
        
    except Exception as e:
        logger.error(f"Heading search failed: {str(e)}")
        return f"Error searching headings: {str(e)}"


async def get_chunk(
    chunk_id: str,
    agent: Optional[object] = None
) -> str:
    """
    Retrieve a specific chunk by its ID. Use this when you have a chunk_id from previous results and want to see its full content.
    
    Args:
        chunk_id: Unique chunk identifier
        agent: Agent instance (injected automatically by Agno)
        
    Returns:
        Chunk content with metadata
    """
    try:
        rag_client = _get_rag_client(agent)
        if not rag_client:
            return "Error: RAG client not available"
        
        result = await rag_client.get_chunk(chunk_id)
        
        if not result:
            return f"Chunk not found: {chunk_id}"
        
        formatted = f"Chunk: {chunk_id}\n"
        formatted += f"Document: {result['doc_id']}\n"
        formatted += f"Source: {result['source']}\n"
        if result['metadata'].get('title'):
            formatted += f"Title: {result['metadata']['title']}\n"
        if result['metadata'].get('heading_path'):
            formatted += f"Section: {' > '.join(result['metadata']['heading_path'])}\n"
        formatted += f"\nContent:\n{result['text']}\n"
        
        return formatted
        
    except Exception as e:
        logger.error(f"Get chunk failed: {str(e)}")
        return f"Error retrieving chunk: {str(e)}"


async def get_neighbors(
    chunk_id: str,
    window: int = 2,
    agent: Optional[object] = None
) -> str:
    """
    Get surrounding chunks for context. Use this to see what comes before and after a specific chunk to understand the full context.
    
    Args:
        chunk_id: Center chunk ID
        window: Number of chunks before/after (default: 2)
        agent: Agent instance (injected automatically by Agno)
        
    Returns:
        Neighbor chunks with positions
    """
    try:
        rag_client = _get_rag_client(agent)
        if not rag_client:
            return "Error: RAG client not available"
        
        result = await rag_client.get_neighbors(chunk_id, window)
        
        if not result.get("neighbors"):
            return f"No neighbors found for chunk: {chunk_id}"
        
        formatted = f"Context for chunk {chunk_id} (window={window}):\n\n"
        
        for neighbor in result["neighbors"]:
            position = neighbor["position"]
            is_center = neighbor["is_center"]
            
            if is_center:
                formatted += f">>> CENTER CHUNK (position 0) <<<\n"
            elif position < 0:
                formatted += f"--- Previous chunk (position {position}) ---\n"
            else:
                formatted += f"+++ Next chunk (position +{position}) +++\n"
            
            formatted += f"{neighbor['text'][:300]}...\n\n"
        
        return formatted
        
    except Exception as e:
        logger.error(f"Get neighbors failed: {str(e)}")
        return f"Error retrieving neighbors: {str(e)}"


async def get_section(
    doc_id: str,
    section_id: str,
    agent: Optional[object] = None
) -> str:
    """
    Retrieve all chunks in a document section. Use this to read an entire section or chapter.
    
    Args:
        doc_id: Document identifier
        section_id: Section identifier
        agent: Agent instance (injected automatically by Agno)
        
    Returns:
        Complete section content
    """
    try:
        rag_client = _get_rag_client(agent)
        if not rag_client:
            return "Error: RAG client not available"
        
        result = await rag_client.get_section(doc_id, section_id)
        
        if not result.get("chunks"):
            return f"Section not found: {doc_id}/{section_id}"
        
        formatted = f"Section: {result['heading']}\n"
        formatted += f"Document: {result['doc_id']}\n"
        formatted += f"Total chunks: {result['total_chunks']}\n\n"
        formatted += "Content:\n"
        formatted += "=" * 80 + "\n"
        
        for chunk in result["chunks"]:
            formatted += f"{chunk['text']}\n\n"
        
        return formatted
        
    except Exception as e:
        logger.error(f"Get section failed: {str(e)}")
        return f"Error retrieving section: {str(e)}"


async def get_outline(
    doc_id: str,
    agent: Optional[object] = None
) -> str:
    """
    Get the hierarchical table of contents for a document. Use this to understand the structure and find specific sections.
    
    Args:
        doc_id: Document identifier
        agent: Agent instance (injected automatically by Agno)
        
    Returns:
        Document outline with hierarchical structure
    """
    try:
        rag_client = _get_rag_client(agent)
        if not rag_client:
            return "Error: RAG client not available"
        
        result = await rag_client.get_outline(doc_id)
        
        if not result.get("outline"):
            return f"Outline not found for document: {doc_id}"
        
        formatted = f"Outline for: {result['title']}\n"
        formatted += f"Document ID: {result['doc_id']}\n\n"
        
        def format_outline(nodes, indent=0):
            text = ""
            for node in nodes:
                prefix = "  " * indent
                text += f"{prefix}- {node['heading']} (Section: {node['section_id']})\n"
                if node.get("children"):
                    text += format_outline(node["children"], indent + 1)
            return text
        
        formatted += format_outline(result["outline"])
        
        return formatted
        
    except Exception as e:
        logger.error(f"Get outline failed: {str(e)}")
        return f"Error retrieving outline: {str(e)}"


async def search_in_document(
    doc_id: str,
    keyword: str,
    top_k: int = 10,
    agent: Optional[object] = None
) -> str:
    """
    Search for a keyword within a specific document. Use this when you know which document to search and want to find specific terms.
    
    Args:
        doc_id: Document identifier
        keyword: Keyword to search for
        top_k: Number of results to return
        agent: Agent instance (injected automatically by Agno)
        
    Returns:
        Matching chunks from the document
    """
    try:
        rag_client = _get_rag_client(agent)
        if not rag_client:
            return "Error: RAG client not available"
        
        result = await rag_client.search_in_document(doc_id, keyword, top_k)
        
        if not result.get("results"):
            return f"No matches found for '{keyword}' in document {doc_id}"
        
        formatted = f"Found {result['total_results']} matches for '{keyword}' in {doc_id}\n\n"
        
        for i, chunk in enumerate(result["results"], 1):
            formatted += f"Match {i} (Score: {chunk['score']:.3f}):\n"
            if chunk['metadata'].get('heading_path'):
                formatted += f"Section: {' > '.join(chunk['metadata']['heading_path'])}\n"
            formatted += f"Content: {chunk['text'][:400]}...\n"
            formatted += f"Chunk ID: {chunk['chunk_id']}\n\n"
        
        return formatted
        
    except Exception as e:
        logger.error(f"Document search failed: {str(e)}")
        return f"Error searching document: {str(e)}"


async def keyword_search(
    query: str,
    top_k: int = 5,
    fields: Optional[List[str]] = None,
    boost: Optional[Dict[str, float]] = None,
    min_score: float = 0.0,
    agent: Optional[object] = None
) -> str:
    """
    Search IBM i documentation using BM25 full-text keyword matching (no embeddings).
    Best for exact term lookups, command names (e.g. CRTJOBQ), and precise lexical queries.

    Args:
        query: Full-text keyword search query
        top_k: Number of results to return (default: 5, max: 20)
        fields: Document fields to search (default: ["text", "title"])
        boost: Per-field boost multipliers, e.g. {"title": 2.0}
        min_score: Minimum BM25 score threshold (default: 0.0 = no filtering)
        agent: Agent instance (injected automatically by Agno)

    Returns:
        Formatted keyword search results ranked by BM25 score
    """
    try:
        rag_client = _get_rag_client(agent)
        if not rag_client:
            return "Error: RAG client not available"

        top_k = min(max(1, top_k), 20)

        result = await rag_client.keyword_search(
            query=query,
            top_k=top_k,
            fields=fields,
            boost=boost,
            min_score=min_score,
        )

        if not result.get("results"):
            return f"No keyword matches found for: {query}"

        parts = [
            f"Keyword search: {result['total_results']} results for: {query}",
            f"(search_type={result.get('search_type', 'keyword')})",
        ]

        for i, chunk in enumerate(result["results"], 1):
            parts.append(f"\nResult {i} (Score: {chunk['score']:.3f}):")
            parts.append(f"Source: {chunk['metadata'].get('title', 'Unknown')}")
            if chunk['metadata'].get('heading_path'):
                parts.append(f"Section: {' > '.join(chunk['metadata']['heading_path'])}")
            parts.append(f"Content: {chunk['text'][:500]}")
            parts.append(f"Chunk ID: {chunk['chunk_id']}")

        return "\n".join(parts)

    except Exception as e:
        logger.error(f"Keyword search failed: {str(e)}")
        return f"Error performing keyword search: {str(e)}"


async def hybrid_search(
    query: str,
    top_k: int = 5,
    keyword_weight: float = 0.3,
    semantic_weight: float = 0.7,
    agent: Optional[object] = None
) -> str:
    """
    Search IBM i documentation using hybrid BM25 + semantic (kNN) search.
    Combines keyword matching with vector similarity for best-of-both-worlds results.
    Use when you want both exact term matches and conceptual relevance.

    Args:
        query: Search query used for both keyword and semantic search
        top_k: Number of results to return (default: 5, max: 20)
        keyword_weight: Weight for BM25 keyword clause, 0.0–1.0 (default: 0.3)
        semantic_weight: Weight for kNN semantic clause, 0.0–1.0 (default: 0.7)
        agent: Agent instance (injected automatically by Agno)

    Returns:
        Formatted hybrid search results with normalised combined scores
    """
    try:
        rag_client = _get_rag_client(agent)
        if not rag_client:
            return "Error: RAG client not available"

        top_k = min(max(1, top_k), 20)

        result = await rag_client.hybrid_search(
            query=query,
            top_k=top_k,
            keyword_weight=keyword_weight,
            semantic_weight=semantic_weight,
        )

        if not result.get("results"):
            return f"No hybrid search results found for: {query}"

        parts = [
            f"Hybrid search: {result['total_results']} results for: {query}",
            f"(keyword_weight={result.get('keyword_weight', keyword_weight)}, "
            f"semantic_weight={result.get('semantic_weight', semantic_weight)})",
        ]

        for i, chunk in enumerate(result["results"], 1):
            parts.append(f"\nResult {i} (Score: {chunk['score']:.3f}):")
            parts.append(f"Source: {chunk['metadata'].get('title', 'Unknown')}")
            if chunk['metadata'].get('heading_path'):
                parts.append(f"Section: {' > '.join(chunk['metadata']['heading_path'])}")
            parts.append(f"Content: {chunk['text'][:500]}")
            parts.append(f"Chunk ID: {chunk['chunk_id']}")

        return "\n".join(parts)

    except Exception as e:
        logger.error(f"Hybrid search failed: {str(e)}")
        return f"Error performing hybrid search: {str(e)}"


async def advanced_search(
    params: Dict[str, Any],
    template_id: Optional[str] = None,
    source: Optional[str] = None,
    agent: Optional[object] = None
) -> str:
    """
    Search IBM i documentation using an OpenSearch Mustache search template.
    Gives full control over the query shape. Use a stored template by template_id
    or supply an inline Mustache template via source.

    Example inline template usage:
        source='{"query":{"match":{"text":"{{q}}"}}, "size": {{n}} }'
        params={"q": "CRTJOBQ", "n": 5}

    Args:
        params: Parameters to inject into the Mustache template
        template_id: ID of a stored OpenSearch search template (optional)
        source: Inline Mustache template string (optional, required if no template_id)
        agent: Agent instance (injected automatically by Agno)

    Returns:
        Formatted advanced search results
    """
    try:
        rag_client = _get_rag_client(agent)
        if not rag_client:
            return "Error: RAG client not available"

        if not template_id and not source:
            return "Error: Either template_id or source must be provided"

        result = await rag_client.advanced_search(
            params=params,
            template_id=template_id,
            source=source,
        )

        if not result.get("results"):
            return f"No results from advanced search (template_id={template_id!r})"

        parts = [
            f"Advanced search: {result['total_results']} results",
            f"(template_id={result.get('template_id')!r}, params={list(params.keys())})",
        ]

        for i, chunk in enumerate(result["results"], 1):
            parts.append(f"\nResult {i} (Score: {chunk['score']:.3f}):")
            parts.append(f"Source: {chunk['metadata'].get('title', 'Unknown')}")
            if chunk['metadata'].get('heading_path'):
                parts.append(f"Section: {' > '.join(chunk['metadata']['heading_path'])}")
            parts.append(f"Content: {chunk['text'][:500]}")
            parts.append(f"Chunk ID: {chunk['chunk_id']}")

        return "\n".join(parts)

    except Exception as e:
        logger.error(f"Advanced search failed: {str(e)}")
        return f"Error performing advanced search: {str(e)}"


# Export all tools
__all__ = [
    "set_rag_client",
    "semantic_search",
    "search_headings",
    "get_chunk",
    "get_neighbors",
    "get_section",
    "get_outline",
    "search_in_document",
    "keyword_search",
    "hybrid_search",
    "advanced_search",
]


