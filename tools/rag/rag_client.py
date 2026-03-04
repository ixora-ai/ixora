"""
RAG API Client
Wraps all RAG API endpoints for the Knowledge Assistant
"""

import httpx
import logging
import os
from typing import List, Dict, Any, Optional

logger = logging.getLogger(__name__)


class RAGAPIClient:
    """
    Client for interacting with RAG API
    Provides methods for all 10 retrieval/search operations
    """
    
    def __init__(
        self,
        base_url: Optional[str] = None,
        timeout: Optional[int] = None
    ):
        """
        Initialize RAG API client
        
        Args:
            base_url: RAG API base URL (default: from environment RAG_API_URL or http://rag-api:8000)
            timeout: Request timeout in seconds (default: 30)
        """
        self.base_url = (base_url or os.getenv("RAG_API_URL", "http://rag-api:8000")).rstrip('/')
        self.timeout = timeout or int(os.getenv("RAG_API_TIMEOUT", "30"))
        
        logger.info(f"RAG API Client initialized: {self.base_url}")
    
    def _get_client(self) -> httpx.AsyncClient:
        """Create a fresh HTTP client for each request to avoid connection issues"""
        return httpx.AsyncClient(
            base_url=self.base_url,
            timeout=self.timeout,
            follow_redirects=True
        )
    
    async def semantic_search(
        self,
        query: str,
        top_k: int = 5
    ) -> Dict[str, Any]:
        """
        Perform semantic vector search
        
        Args:
            query: Natural language query
            top_k: Number of results to return
            
        Returns:
            Search results with relevance scores
        """
        async with self._get_client() as client:
            try:
                response = await client.post(
                    "/retrieve",
                    json={"query": query, "top_k": top_k}
                )
                response.raise_for_status()
                return response.json()
            except Exception as e:
                logger.error(f"Semantic search failed: {str(e)}")
                raise
    
    async def search_headings(
        self,
        query: str,
        top_k: int = 5
    ) -> Dict[str, Any]:
        """
        Search document headings/table of contents
        
        Args:
            query: Search query for headings
            top_k: Number of results to return
            
        Returns:
            Heading results with metadata
        """
        async with self._get_client() as client:
            try:
                response = await client.post(
                    "/headings",
                    json={"query": query, "top_k": top_k}
                )
                response.raise_for_status()
                return response.json()
            except Exception as e:
                logger.error(f"Headings search failed: {str(e)}")
                raise
    
    async def get_chunk(
        self,
        chunk_id: str
    ) -> Dict[str, Any]:
        """
        Get a specific chunk by ID
        
        Args:
            chunk_id: Unique chunk identifier
            
        Returns:
            Chunk data with metadata
        """
        async with self._get_client() as client:
            try:
                response = await client.get(f"/chunk/{chunk_id}")
                response.raise_for_status()
                return response.json()
            except Exception as e:
                logger.error(f"Get chunk failed: {str(e)}")
                raise
    
    async def get_neighbors(
        self,
        chunk_id: str,
        window: int = 2
    ) -> Dict[str, Any]:
        """
        Get surrounding chunks for context expansion
        
        Args:
            chunk_id: Center chunk ID
            window: Number of chunks before/after
            
        Returns:
            List of neighbor chunks with positions
        """
        async with self._get_client() as client:
            try:
                response = await client.get(
                    f"/chunk/{chunk_id}/neighbors",
                    params={"window": window}
                )
                response.raise_for_status()
                return response.json()
            except Exception as e:
                logger.error(f"Get neighbors failed: {str(e)}")
                raise
    
    async def get_section(
        self,
        doc_id: str,
        section_id: str
    ) -> Dict[str, Any]:
        """
        Get all chunks in a document section
        
        Args:
            doc_id: Document identifier
            section_id: Section identifier
            
        Returns:
            Section data with all chunks
        """
        async with self._get_client() as client:
            try:
                response = await client.get(
                    f"/document/{doc_id}/section/{section_id}"
                )
                response.raise_for_status()
                return response.json()
            except Exception as e:
                logger.error(f"Get section failed: {str(e)}")
                raise
    
    async def get_outline(
        self,
        doc_id: str
    ) -> Dict[str, Any]:
        """
        Get hierarchical outline/TOC for a document
        
        Args:
            doc_id: Document identifier
            
        Returns:
            Document outline with hierarchical structure
        """
        async with self._get_client() as client:
            try:
                response = await client.get(
                    f"/document/{doc_id}/outline"
                )
                response.raise_for_status()
                return response.json()
            except Exception as e:
                logger.error(f"Get outline failed: {str(e)}")
                raise
    
    async def search_in_document(
        self,
        doc_id: str,
        keyword: str,
        top_k: int = 10
    ) -> Dict[str, Any]:
        """
        Search for keyword within a specific document
        
        Args:
            doc_id: Document identifier
            keyword: Keyword to search for
            top_k: Number of results to return
            
        Returns:
            List of matching chunks
        """
        async with self._get_client() as client:
            try:
                response = await client.post(
                    f"/document/{doc_id}/search",
                    json={"keyword": keyword, "top_k": top_k}
                )
                response.raise_for_status()
                return response.json()
            except Exception as e:
                logger.error(f"Document search failed: {str(e)}")
                raise
    
    async def keyword_search(
        self,
        query: str,
        top_k: int = 5,
        fields: Optional[List[str]] = None,
        boost: Optional[Dict[str, float]] = None,
        min_score: float = 0.0
    ) -> Dict[str, Any]:
        """
        Perform BM25 full-text keyword search (no embeddings)

        Args:
            query: Full-text keyword search query
            top_k: Number of results to return
            fields: Document fields to search (default: ["text", "title"])
            boost: Per-field boost multipliers (e.g. {"title": 2.0})
            min_score: Minimum BM25 score threshold

        Returns:
            Keyword search results ranked by BM25 score
        """
        async with self._get_client() as client:
            try:
                payload: Dict[str, Any] = {
                    "query": query,
                    "top_k": top_k,
                    "fields": fields or ["text", "title"],
                    "boost": boost or {},
                    "min_score": min_score,
                }
                response = await client.post("/search/keyword", json=payload)
                response.raise_for_status()
                return response.json()
            except Exception as e:
                logger.error(f"Keyword search failed: {str(e)}")
                raise

    async def hybrid_search(
        self,
        query: str,
        top_k: int = 5,
        keyword_weight: float = 0.3,
        semantic_weight: float = 0.7
    ) -> Dict[str, Any]:
        """
        Perform hybrid BM25 + semantic (kNN) search

        Args:
            query: Search query used for both keyword and semantic search
            top_k: Number of results to return
            keyword_weight: Weight for BM25 keyword clause (0.0–1.0)
            semantic_weight: Weight for kNN semantic clause (0.0–1.0)

        Returns:
            Hybrid search results with normalised combined scores
        """
        async with self._get_client() as client:
            try:
                payload: Dict[str, Any] = {
                    "query": query,
                    "top_k": top_k,
                    "keyword_weight": keyword_weight,
                    "semantic_weight": semantic_weight,
                }
                response = await client.post("/search/hybrid", json=payload)
                response.raise_for_status()
                return response.json()
            except Exception as e:
                logger.error(f"Hybrid search failed: {str(e)}")
                raise

    async def advanced_search(
        self,
        params: Dict[str, Any],
        template_id: Optional[str] = None,
        source: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Perform agent-controlled search via OpenSearch Mustache templates

        Args:
            params: Parameters to inject into the Mustache template
            template_id: ID of a stored OpenSearch search template
            source: Inline Mustache template string

        Returns:
            Advanced search results
        """
        async with self._get_client() as client:
            try:
                payload: Dict[str, Any] = {"params": params}
                if template_id:
                    payload["template_id"] = template_id
                if source:
                    payload["source"] = source
                response = await client.post("/search/advanced", json=payload)
                response.raise_for_status()
                return response.json()
            except Exception as e:
                logger.error(f"Advanced search failed: {str(e)}")
                raise

    async def health_check(self) -> Dict[str, Any]:
        """
        Check RAG API health
        
        Returns:
            Health status
        """
        async with self._get_client() as client:
            try:
                response = await client.get("/health")
                response.raise_for_status()
                return response.json()
            except Exception as e:
                logger.error(f"Health check failed: {str(e)}")
                raise


