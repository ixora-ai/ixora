"""
RAG Tools Package
Contains 10 retrieval tools for IBM i documentation search
"""

from .rag_tools import (
    set_rag_client,
    semantic_search,
    search_headings,
    get_chunk,
    get_neighbors,
    get_section,
    get_outline,
    search_in_document,
    keyword_search,
    hybrid_search,
    advanced_search,
)

from .rag_client import RAGAPIClient

__all__ = [
    "RAGAPIClient",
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

# Made with Bob
