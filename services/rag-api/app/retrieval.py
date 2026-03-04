"""
OpenSearch integration for vector similarity search
Handles kNN queries and result formatting
"""

import logging
from typing import List, Dict, Any, Optional
from opensearchpy import OpenSearch, exceptions as opensearch_exceptions
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type

from .config import settings
from .models import DocumentChunk

logger = logging.getLogger(__name__)


class OpenSearchClient:
    """
    Manages OpenSearch connection and kNN vector search operations
    """
    
    def __init__(
        self,
        host: Optional[str] = None,
        port: Optional[int] = None,
        index_name: Optional[str] = None
    ):
        """
        Initialize OpenSearch client
        
        Args:
            host: OpenSearch hostname (default: settings.opensearch_host)
            port: OpenSearch port (default: settings.opensearch_port)
            index_name: Index name (default: settings.opensearch_index)
        """
        self.host = host or settings.opensearch_host
        self.port = port or settings.opensearch_port
        self.index_name = index_name or settings.opensearch_index
        
        self.client: Optional[OpenSearch] = None
        
        logger.info(
            f"Initializing OpenSearchClient: "
            f"host={self.host}, port={self.port}, index={self.index_name}"
        )
    
    def connect(self) -> None:
        """
        Establish connection to OpenSearch
        
        Raises:
            ConnectionError: If connection fails
        """
        try:
            logger.info(f"Connecting to OpenSearch at {self.host}:{self.port}")
            
            self.client = OpenSearch(
                hosts=[{"host": self.host, "port": self.port}],
                http_compress=True,
                use_ssl=False,  # Security disabled for PoC
                verify_certs=False,
                ssl_assert_hostname=False,
                ssl_show_warn=False,
                timeout=settings.opensearch_timeout,
                max_retries=settings.opensearch_max_retries,
                retry_on_timeout=True
            )
            
            # Test connection
            info = self.client.info()
            logger.info(
                f"Connected to OpenSearch cluster: {info.get('cluster_name', 'unknown')}, "
                f"version: {info.get('version', {}).get('number', 'unknown')}"
            )
            
        except Exception as e:
            logger.error(f"Failed to connect to OpenSearch: {str(e)}")
            raise ConnectionError(f"OpenSearch connection failed: {str(e)}")
    
    def is_connected(self) -> bool:
        """Check if client is connected to OpenSearch"""
        if self.client is None:
            return False
        
        try:
            self.client.ping()
            return True
        except Exception:
            return False
    
    def get_cluster_health(self) -> Dict[str, Any]:
        """
        Get OpenSearch cluster health information
        
        Returns:
            Dictionary with cluster health details
            
        Raises:
            RuntimeError: If client is not connected
        """
        if not self.is_connected():
            raise RuntimeError("Client not connected. Call connect() first.")
        
        try:
            health = self.client.cluster.health()
            return {
                "cluster_name": health.get("cluster_name"),
                "status": health.get("status"),
                "number_of_nodes": health.get("number_of_nodes"),
                "active_shards": health.get("active_shards"),
                "unassigned_shards": health.get("unassigned_shards")
            }
        except Exception as e:
            logger.error(f"Failed to get cluster health: {str(e)}")
            raise RuntimeError(f"Cluster health check failed: {str(e)}")
    
    def index_exists(self) -> bool:
        """
        Check if the configured index exists
        
        Returns:
            True if index exists, False otherwise
        """
        if not self.is_connected():
            return False
        
        try:
            return self.client.indices.exists(index=self.index_name)
        except Exception as e:
            logger.error(f"Failed to check index existence: {str(e)}")
            return False
    
    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
        retry=retry_if_exception_type(opensearch_exceptions.ConnectionError),
        reraise=True
    )
    def search_similar(
        self,
        query_vector: List[float],
        top_k: int = 5,
        min_score: Optional[float] = None
    ) -> List[DocumentChunk]:
        """
        Perform kNN vector similarity search
        
        Args:
            query_vector: Query embedding vector
            top_k: Number of results to return
            min_score: Minimum similarity score threshold (optional)
            
        Returns:
            List of DocumentChunk objects ranked by similarity
            
        Raises:
            RuntimeError: If client is not connected or search fails
            ValueError: If query_vector dimension doesn't match index
        """
        if not self.is_connected():
            raise RuntimeError("Client not connected. Call connect() first.")
        
        if not self.index_exists():
            raise RuntimeError(
                f"Index '{self.index_name}' does not exist. "
                f"Ensure snapshot has been restored."
            )
        
        # Validate vector dimension
        if len(query_vector) != settings.embedding_dimension:
            raise ValueError(
                f"Query vector dimension ({len(query_vector)}) does not match "
                f"expected dimension ({settings.embedding_dimension})"
            )
        
        min_score = min_score or settings.min_score
        
        try:
            logger.info(
                f"Searching index '{self.index_name}' with top_k={top_k}, "
                f"min_score={min_score}"
            )
            
            # Build kNN query
            query = {
                "size": top_k,
                "query": {
                    "knn": {
                        "text_vector": {
                            "vector": query_vector,
                            "k": top_k
                        }
                    }
                },
                "_source": [
                    "text",
                    "source_uri",
                    "doc_id",
                    "chunk_id",
                    "title",
                    "heading_path",
                    "level"
                ]
            }
            
            # Add score threshold if specified
            if min_score > 0:
                query["min_score"] = min_score
            
            # Execute search
            response = self.client.search(
                index=self.index_name,
                body=query
            )
            
            # Parse results
            hits = response.get("hits", {}).get("hits", [])
            logger.info(f"Found {len(hits)} results")
            
            # Convert to DocumentChunk objects
            results = []
            for hit in hits:
                source = hit.get("_source", {})
                score = hit.get("_score", 0.0)
                
                # Normalize score to 0-1 range (OpenSearch scores can be > 1)
                # For cosine similarity with normalized vectors, score should be in [0, 2]
                # We map it to [0, 1] for consistency
                normalized_score = min(score / 2.0, 1.0)
                
                chunk = DocumentChunk(
                    text=source.get("text", ""),
                    source=source.get("source_uri", "unknown"),
                    doc_id=source.get("doc_id", "unknown"),
                    chunk_id=source.get("chunk_id", hit.get("_id", "unknown")),
                    score=normalized_score,
                    metadata={
                        "title": source.get("title"),
                        "heading_path": source.get("heading_path"),
                        "level": source.get("level")
                    }
                )
                results.append(chunk)
            
            return results
            
        except opensearch_exceptions.ConnectionError as e:
            logger.error(f"OpenSearch connection error during search: {str(e)}")
            raise
        except Exception as e:
            logger.error(f"Search failed: {str(e)}")
            raise RuntimeError(f"Vector search failed: {str(e)}")
    
    def get_index_stats(self) -> Dict[str, Any]:
        """
        Get statistics about the index
        
        Returns:
            Dictionary with index statistics
            
        Raises:
            RuntimeError: If client is not connected or index doesn't exist
        """
        if not self.is_connected():
            raise RuntimeError("Client not connected. Call connect() first.")
        
        if not self.index_exists():
            raise RuntimeError(f"Index '{self.index_name}' does not exist")
        
        try:
            stats = self.client.indices.stats(index=self.index_name)
            index_stats = stats.get("indices", {}).get(self.index_name, {})
            
            return {
                "document_count": index_stats.get("total", {}).get("docs", {}).get("count", 0),
                "store_size": index_stats.get("total", {}).get("store", {}).get("size_in_bytes", 0),
                "index_name": self.index_name
            }
        except Exception as e:
            logger.error(f"Failed to get index stats: {str(e)}")
            raise RuntimeError(f"Index stats retrieval failed: {str(e)}")
    
    def search_headings(
        self,
        query: str,
        top_k: int = 5,
        filters: Optional[Dict[str, Any]] = None
    ) -> List[Dict[str, Any]]:
        """
        Search document headings/table of contents
        
        Args:
            query: Search query for headings
            top_k: Number of results to return
            filters: Optional filters to apply
            
        Returns:
            List of heading results with metadata
        """
        if not self.is_connected():
            raise RuntimeError("Client not connected. Call connect() first.")
        
        if not self.index_exists():
            raise RuntimeError(f"Index '{self.index_name}' does not exist")
        
        try:
            # Build query to search heading metadata
            search_query = {
                "size": top_k,
                "query": {
                    "bool": {
                        "must": [
                            {
                                "match": {
                                    "heading_path": {
                                        "query": query,
                                        "boost": 2.0
                                    }
                                }
                            }
                        ],
                        "should": [
                            {
                                "match": {
                                    "text": query
                                }
                            }
                        ]
                    }
                },
                "_source": [
                    "doc_id",
                    "heading_path",
                    "level",
                    "heading_id",
                    "title"
                ]
            }
            
            # Add filters if provided
            if filters:
                search_query["query"]["bool"]["filter"] = []
                for key, value in filters.items():
                    search_query["query"]["bool"]["filter"].append({
                        "term": {f"metadata.{key}": value}
                    })
            
            response = self.client.search(
                index=self.index_name,
                body=search_query
            )
            
            hits = response.get("hits", {}).get("hits", [])
            results = []
            
            for hit in hits:
                source = hit.get("_source", {})
                score = hit.get("_score", 0.0)
                heading_path = source.get("heading_path", [])
                
                results.append({
                    "heading_text": heading_path[-1] if heading_path else "",
                    "heading_path": heading_path,
                    "level": source.get("level", 1),
                    "doc_id": source.get("doc_id", ""),
                    "section_id": source.get("heading_id", ""),
                    "page": None,  # Not available in current schema
                    "score": min(score / 10.0, 1.0)  # Normalize BM25 score
                })
            
            return results
            
        except Exception as e:
            logger.error(f"Headings search failed: {str(e)}")
            raise RuntimeError(f"Headings search failed: {str(e)}")
    
    def get_chunk_by_id(self, chunk_id: str) -> Optional[Dict[str, Any]]:
        """
        Retrieve a specific chunk by its ID
        
        Args:
            chunk_id: Unique chunk identifier
            
        Returns:
            Chunk data or None if not found
        """
        if not self.is_connected():
            raise RuntimeError("Client not connected. Call connect() first.")
        
        try:
            response = self.client.get(
                index=self.index_name,
                id=chunk_id
            )
            
            if response.get("found"):
                source = response.get("_source", {})
                return {
                    "chunk_id": chunk_id,
                    "doc_id": source.get("doc_id", ""),
                    "text": source.get("text", ""),
                    "source": source.get("source_uri", ""),
                    "metadata": {
                        "title": source.get("title"),
                        "heading_path": source.get("heading_path"),
                        "level": source.get("level")
                    }
                }
            return None
            
        except opensearch_exceptions.NotFoundError:
            return None
        except Exception as e:
            logger.error(f"Chunk retrieval failed: {str(e)}")
            raise RuntimeError(f"Chunk retrieval failed: {str(e)}")
    
    def get_neighbor_chunks(
        self,
        chunk_id: str,
        window: int = 2
    ) -> List[Dict[str, Any]]:
        """
        Get surrounding chunks for context expansion
        
        Args:
            chunk_id: Center chunk ID
            window: Number of chunks before/after to retrieve
            
        Returns:
            List of chunks with position information
        """
        if not self.is_connected():
            raise RuntimeError("Client not connected. Call connect() first.")
        
        try:
            # First get the center chunk to find doc_id and chunk_index
            center_chunk = self.get_chunk_by_id(chunk_id)
            if not center_chunk:
                raise ValueError(f"Chunk {chunk_id} not found")
            
            doc_id = center_chunk["doc_id"]
            
            # Build neighbor list using prev/next chunk IDs
            neighbors = []
            current_id = chunk_id
            
            # Get previous chunks
            for i in range(window, 0, -1):
                try:
                    prev_response = self.client.get(index=self.index_name, id=current_id)
                    if prev_response.get("found"):
                        prev_id = prev_response["_source"].get("prev_chunk_id")
                        if prev_id:
                            prev_chunk = self.get_chunk_by_id(prev_id)
                            if prev_chunk:
                                neighbors.insert(0, {
                                    "position": -i,
                                    "chunk_id": prev_id,
                                    "text": prev_chunk["text"],
                                    "is_center": False
                                })
                                current_id = prev_id
                        else:
                            break
                except:
                    break
            
            # Add center chunk
            neighbors.append({
                "position": 0,
                "chunk_id": chunk_id,
                "text": center_chunk["text"],
                "is_center": True
            })
            
            # Get next chunks
            current_id = chunk_id
            for i in range(1, window + 1):
                try:
                    next_response = self.client.get(index=self.index_name, id=current_id)
                    if next_response.get("found"):
                        next_id = next_response["_source"].get("next_chunk_id")
                        if next_id:
                            next_chunk = self.get_chunk_by_id(next_id)
                            if next_chunk:
                                neighbors.append({
                                    "position": i,
                                    "chunk_id": next_id,
                                    "text": next_chunk["text"],
                                    "is_center": False
                                })
                                current_id = next_id
                        else:
                            break
                except:
                    break
            
            return neighbors
            
        except Exception as e:
            logger.error(f"Neighbor chunks retrieval failed: {str(e)}")
            raise RuntimeError(f"Neighbor chunks retrieval failed: {str(e)}")
    
    def get_document_section(
        self,
        doc_id: str,
        section_id: str
    ) -> Dict[str, Any]:
        """
        Retrieve all chunks in a document section
        
        Args:
            doc_id: Document identifier
            section_id: Section identifier
            
        Returns:
            Section data with all chunks
        """
        if not self.is_connected():
            raise RuntimeError("Client not connected. Call connect() first.")
        
        try:
            query = {
                "size": 1000,  # Max chunks per section
                "query": {
                    "bool": {
                        "must": [
                            {"term": {"doc_id": doc_id}},
                            {"term": {"heading_id": section_id}}
                        ]
                    }
                },
                "_source": ["text", "source_uri", "doc_id", "chunk_id", "title", "heading_path", "level"]
            }
            
            response = self.client.search(
                index=self.index_name,
                body=query
            )
            
            hits = response.get("hits", {}).get("hits", [])
            
            if not hits:
                raise ValueError(f"Section {section_id} not found in document {doc_id}")
            
            # Get heading from first chunk
            first_chunk = hits[0].get("_source", {})
            heading_path = first_chunk.get("heading_path", [])
            heading = heading_path[-1] if heading_path else ""
            
            chunks = []
            for hit in hits:
                source = hit.get("_source", {})
                chunks.append({
                    "text": source.get("text", ""),
                    "source": source.get("source_uri", ""),
                    "doc_id": source.get("doc_id", ""),
                    "chunk_id": hit.get("_id", ""),
                    "score": 1.0,  # All chunks in section are equally relevant
                    "metadata": {
                        "title": source.get("title"),
                        "heading_path": source.get("heading_path"),
                        "level": source.get("level")
                    }
                })
            
            return {
                "doc_id": doc_id,
                "section_id": section_id,
                "heading": heading,
                "chunks": chunks,
                "total_chunks": len(chunks)
            }
            
        except Exception as e:
            logger.error(f"Section retrieval failed: {str(e)}")
            raise RuntimeError(f"Section retrieval failed: {str(e)}")
    
    def get_document_outline(self, doc_id: str) -> Dict[str, Any]:
        """
        Get hierarchical outline/TOC for a document
        
        Args:
            doc_id: Document identifier
            
        Returns:
            Document outline with hierarchical structure
        """
        if not self.is_connected():
            raise RuntimeError("Client not connected. Call connect() first.")
        
        try:
            # Query all chunks with headings in the document
            query = {
                "size": 1000,
                "query": {
                    "bool": {
                        "must": [
                            {"term": {"doc_id": doc_id}},
                            {"exists": {"field": "heading_path"}}
                        ]
                    }
                },
                "_source": [
                    "heading_path",
                    "level",
                    "heading_id",
                    "title"
                ],
                "collapse": {
                    "field": "heading_id.keyword"
                }
            }
            
            response = self.client.search(
                index=self.index_name,
                body=query
            )
            
            hits = response.get("hits", {}).get("hits", [])
            
            if not hits:
                raise ValueError(f"Document {doc_id} not found or has no headings")
            
            # Get document title from first chunk
            first_chunk = hits[0].get("_source", {})
            title = first_chunk.get("title", doc_id)
            
            # Build flat list of outline nodes
            nodes = []
            for hit in hits:
                source = hit.get("_source", {})
                heading_path = source.get("heading_path", [])
                
                nodes.append({
                    "level": source.get("level", 1),
                    "heading": heading_path[-1] if heading_path else "",
                    "section_id": source.get("heading_id", ""),
                    "page": None,  # Not available in current schema
                    "children": []
                })
            
            # Build hierarchical structure
            def build_hierarchy(nodes_list):
                if not nodes_list:
                    return []
                
                root_nodes = []
                stack = []
                
                for node in nodes_list:
                    # Pop stack until we find parent level
                    while stack and stack[-1]["level"] >= node["level"]:
                        stack.pop()
                    
                    if stack:
                        # Add as child to parent
                        stack[-1]["children"].append(node)
                    else:
                        # Top level node
                        root_nodes.append(node)
                    
                    stack.append(node)
                
                return root_nodes
            
            outline = build_hierarchy(nodes)
            
            return {
                "doc_id": doc_id,
                "title": title,
                "outline": outline
            }
            
        except Exception as e:
            logger.error(f"Outline retrieval failed: {str(e)}")
            raise RuntimeError(f"Outline retrieval failed: {str(e)}")
    
    def search_in_document(
        self,
        doc_id: str,
        keyword: str,
        top_k: int = 10
    ) -> List[Dict[str, Any]]:
        """
        Search for keyword within a specific document
        
        Args:
            doc_id: Document identifier
            keyword: Keyword to search for
            top_k: Number of results to return
            
        Returns:
            List of matching chunks
        """
        if not self.is_connected():
            raise RuntimeError("Client not connected. Call connect() first.")
        
        try:
            query = {
                "size": top_k,
                "query": {
                    "bool": {
                        "must": [
                            {"term": {"doc_id": doc_id}},
                            {
                                "match_phrase": {
                                    "text": {
                                        "query": keyword,
                                        "slop": 2
                                    }
                                }
                            }
                        ]
                    }
                },
                "highlight": {
                    "fields": {
                        "text": {
                            "fragment_size": 150,
                            "number_of_fragments": 3
                        }
                    }
                },
                "_source": ["text", "source_uri", "doc_id", "chunk_id", "title", "heading_path", "level"]
            }
            
            response = self.client.search(
                index=self.index_name,
                body=query
            )
            
            hits = response.get("hits", {}).get("hits", [])
            results = []
            
            for hit in hits:
                source = hit.get("_source", {})
                score = hit.get("_score", 0.0)
                
                results.append({
                    "text": source.get("text", ""),
                    "source": source.get("source_uri", ""),
                    "doc_id": source.get("doc_id", ""),
                    "chunk_id": hit.get("_id", ""),
                    "score": min(score / 10.0, 1.0),  # Normalize BM25 score
                    "metadata": {
                        "title": source.get("title"),
                        "heading_path": source.get("heading_path"),
                        "level": source.get("level")
                    }
                })
            
            return results
            
        except Exception as e:
            logger.error(f"Document search failed: {str(e)}")
            raise RuntimeError(f"Document search failed: {str(e)}")
    
    def ensure_hybrid_pipeline(
        self,
        keyword_weight: float = 0.3,
        semantic_weight: float = 0.7
    ) -> None:
        """
        Create or update the OpenSearch normalization pipeline for hybrid search.

        This is idempotent — safe to call multiple times. The pipeline is
        (re-)created with the supplied weights before each hybrid search so
        that per-request weight customisation works correctly.

        Args:
            keyword_weight: Weight for the BM25 keyword clause
            semantic_weight: Weight for the kNN semantic clause
        """
        if not self.is_connected():
            raise RuntimeError("Client not connected. Call connect() first.")

        # Normalise weights so they sum to 1.0
        total = keyword_weight + semantic_weight
        if total <= 0:
            raise ValueError("keyword_weight + semantic_weight must be > 0")
        kw = keyword_weight / total
        sw = semantic_weight / total

        pipeline_body = {
            "description": "Post processor for hybrid search (iAssist RAG)",
            "phase_results_processors": [
                {
                    "normalization-processor": {
                        "normalization": {
                            "technique": "min_max"
                        },
                        "combination": {
                            "technique": "arithmetic_mean",
                            "parameters": {
                                "weights": [round(kw, 4), round(sw, 4)]
                            }
                        }
                    }
                }
            ]
        }

        try:
            self.client.transport.perform_request(
                "PUT",
                "/_search/pipeline/nlp-search-pipeline",
                body=pipeline_body
            )
            logger.info(
                f"Hybrid search pipeline configured: "
                f"keyword_weight={round(kw, 4)}, semantic_weight={round(sw, 4)}"
            )
        except Exception as e:
            logger.error(f"Failed to configure hybrid search pipeline: {str(e)}")
            raise RuntimeError(f"Pipeline configuration failed: {str(e)}")

    # ------------------------------------------------------------------
    # Keyword Search
    # ------------------------------------------------------------------

    def search_keyword(
        self,
        query: str,
        top_k: int = 5,
        fields: Optional[List[str]] = None,
        boost: Optional[Dict[str, float]] = None,
        min_score: float = 0.0
    ) -> List[DocumentChunk]:
        """
        Perform BM25 full-text keyword search using a multi_match query.

        No embeddings are generated — this is pure lexical matching.

        Args:
            query: Full-text search query
            top_k: Number of results to return
            fields: Document fields to search (default: ["text", "title"])
            boost: Per-field boost multipliers (e.g. {"title": 2.0})
            min_score: Minimum BM25 score threshold

        Returns:
            List of DocumentChunk objects ranked by BM25 score
        """
        if not self.is_connected():
            raise RuntimeError("Client not connected. Call connect() first.")

        if not self.index_exists():
            raise RuntimeError(
                f"Index '{self.index_name}' does not exist. "
                "Ensure snapshot has been restored."
            )

        fields = fields or ["text", "title"]
        boost = boost or {}

        # Build field list with optional boost notation ("title^2.0")
        boosted_fields = []
        for field in fields:
            if field in boost:
                boosted_fields.append(f"{field}^{boost[field]}")
            else:
                boosted_fields.append(field)

        search_query: Dict[str, Any] = {
            "size": top_k,
            "_source": {
                "excludes": ["text_vector"]
            },
            "query": {
                "multi_match": {
                    "query": query,
                    "fields": boosted_fields,
                    "type": "best_fields"
                }
            }
        }

        if min_score > 0:
            search_query["min_score"] = min_score

        try:
            logger.info(
                f"Keyword search: query='{query[:50]}', top_k={top_k}, "
                f"fields={boosted_fields}"
            )

            response = self.client.search(
                index=self.index_name,
                body=search_query
            )

            hits = response.get("hits", {}).get("hits", [])
            logger.info(f"Keyword search found {len(hits)} results")

            results = []
            for hit in hits:
                source = hit.get("_source", {})
                raw_score = hit.get("_score", 0.0)
                # Normalise BM25 score to [0, 1] range
                normalised_score = min(raw_score / 10.0, 1.0)

                results.append(DocumentChunk(
                    text=source.get("text", ""),
                    source=source.get("source_uri", "unknown"),
                    doc_id=source.get("doc_id", "unknown"),
                    chunk_id=source.get("chunk_id", hit.get("_id", "unknown")),
                    score=normalised_score,
                    metadata={
                        "title": source.get("title"),
                        "heading_path": source.get("heading_path"),
                        "level": source.get("level"),
                        "raw_bm25_score": raw_score
                    }
                ))

            return results

        except opensearch_exceptions.ConnectionError as e:
            logger.error(f"OpenSearch connection error during keyword search: {str(e)}")
            raise
        except Exception as e:
            logger.error(f"Keyword search failed: {str(e)}")
            raise RuntimeError(f"Keyword search failed: {str(e)}")

    # ------------------------------------------------------------------
    # Hybrid Search
    # ------------------------------------------------------------------

    def search_hybrid(
        self,
        query: str,
        query_vector: List[float],
        top_k: int = 5,
        keyword_weight: float = 0.3,
        semantic_weight: float = 0.7
    ) -> List[DocumentChunk]:
        """
        Perform hybrid BM25 + kNN search with score normalisation.

        Combines a ``match`` query (BM25) and a ``knn`` query (vector
        similarity) using OpenSearch's ``hybrid`` query type.  Scores are
        merged by the ``nlp-search-pipeline`` normalization-processor
        (min_max + arithmetic_mean) which is configured before each call.

        Args:
            query: Search query text (used for both BM25 and embedding)
            query_vector: Pre-computed query embedding vector
            top_k: Number of results to return
            keyword_weight: Weight for BM25 clause (normalised internally)
            semantic_weight: Weight for kNN clause (normalised internally)

        Returns:
            List of DocumentChunk objects ranked by combined score
        """
        if not self.is_connected():
            raise RuntimeError("Client not connected. Call connect() first.")

        if not self.index_exists():
            raise RuntimeError(
                f"Index '{self.index_name}' does not exist. "
                "Ensure snapshot has been restored."
            )

        if len(query_vector) != settings.embedding_dimension:
            raise ValueError(
                f"Query vector dimension ({len(query_vector)}) does not match "
                f"expected dimension ({settings.embedding_dimension})"
            )

        # Configure the pipeline with the requested weights
        self.ensure_hybrid_pipeline(keyword_weight, semantic_weight)

        search_query: Dict[str, Any] = {
            "size": top_k,
            "_source": {
                "excludes": ["text_vector"]
            },
            "query": {
                "hybrid": {
                    "queries": [
                        {
                            "match": {
                                "text": {
                                    "query": query
                                }
                            }
                        },
                        {
                            "knn": {
                                "text_vector": {
                                    "vector": query_vector,
                                    "k": top_k
                                }
                            }
                        }
                    ]
                }
            }
        }

        try:
            logger.info(
                f"Hybrid search: query='{query[:50]}', top_k={top_k}, "
                f"keyword_weight={keyword_weight}, semantic_weight={semantic_weight}"
            )

            response = self.client.search(
                index=self.index_name,
                body=search_query,
                params={"search_pipeline": "nlp-search-pipeline"}
            )

            hits = response.get("hits", {}).get("hits", [])
            logger.info(f"Hybrid search found {len(hits)} results")

            results = []
            for hit in hits:
                source = hit.get("_source", {})
                # Scores from the normalization pipeline are already in [0, 1]
                score = min(float(hit.get("_score", 0.0)), 1.0)

                results.append(DocumentChunk(
                    text=source.get("text", ""),
                    source=source.get("source_uri", "unknown"),
                    doc_id=source.get("doc_id", "unknown"),
                    chunk_id=source.get("chunk_id", hit.get("_id", "unknown")),
                    score=score,
                    metadata={
                        "title": source.get("title"),
                        "heading_path": source.get("heading_path"),
                        "level": source.get("level")
                    }
                ))

            return results

        except opensearch_exceptions.ConnectionError as e:
            logger.error(f"OpenSearch connection error during hybrid search: {str(e)}")
            raise
        except Exception as e:
            logger.error(f"Hybrid search failed: {str(e)}")
            raise RuntimeError(f"Hybrid search failed: {str(e)}")

    # ------------------------------------------------------------------
    # Advanced / Template Search
    # ------------------------------------------------------------------

    def search_advanced_template(
        self,
        params: Dict[str, Any],
        template_id: Optional[str] = None,
        source: Optional[str] = None
    ) -> List[DocumentChunk]:
        """
        Execute a Mustache search template against the index.

        Supports both stored templates (referenced by ``template_id``) and
        inline templates (provided as a ``source`` string).  At least one of
        ``template_id`` or ``source`` must be supplied.

        Mustache syntax supported by OpenSearch:
        - ``{{var}}`` — variable substitution
        - ``{{#var}}…{{/var}}`` — conditional / loop sections
        - ``{{^var}}…{{/var}}`` — inverted sections (if-not)
        - ``{{#join}}{{array}}{{/join}}`` — array join
        - ``{{#toJson}}{{var}}{{/toJson}}`` — JSON serialisation

        Args:
            params: Parameters to inject into the template
            template_id: ID of a stored OpenSearch search template
            source: Inline Mustache template string

        Returns:
            List of DocumentChunk objects from the template search results

        Raises:
            ValueError: If neither template_id nor source is provided
            RuntimeError: If the search fails
        """
        if not self.is_connected():
            raise RuntimeError("Client not connected. Call connect() first.")

        if not self.index_exists():
            raise RuntimeError(
                f"Index '{self.index_name}' does not exist. "
                "Ensure snapshot has been restored."
            )

        if not template_id and not source:
            raise ValueError(
                "At least one of 'template_id' or 'source' must be provided"
            )

        # Build the search template request body
        template_body: Dict[str, Any] = {"params": params}
        if template_id:
            template_body["id"] = template_id
        else:
            template_body["source"] = source

        try:
            logger.info(
                f"Advanced template search: "
                f"template_id={template_id!r}, params_keys={list(params.keys())}"
            )

            response = self.client.search_template(
                index=self.index_name,
                body=template_body
            )

            hits = response.get("hits", {}).get("hits", [])
            logger.info(f"Advanced template search found {len(hits)} results")

            results = []
            for hit in hits:
                source_doc = hit.get("_source", {})
                raw_score = hit.get("_score", 0.0)
                # Normalise score — template queries may use BM25 or other scorers
                normalised_score = min(raw_score / 10.0, 1.0) if raw_score else 0.0

                results.append(DocumentChunk(
                    text=source_doc.get("text", ""),
                    source=source_doc.get("source_uri", "unknown"),
                    doc_id=source_doc.get("doc_id", "unknown"),
                    chunk_id=source_doc.get("chunk_id", hit.get("_id", "unknown")),
                    score=normalised_score,
                    metadata={
                        "title": source_doc.get("title"),
                        "heading_path": source_doc.get("heading_path"),
                        "level": source_doc.get("level"),
                        "raw_score": raw_score
                    }
                ))

            return results

        except opensearch_exceptions.ConnectionError as e:
            logger.error(f"OpenSearch connection error during template search: {str(e)}")
            raise
        except Exception as e:
            logger.error(f"Advanced template search failed: {str(e)}")
            raise RuntimeError(f"Advanced template search failed: {str(e)}")

    def close(self) -> None:
        """Close OpenSearch connection"""
        if self.client:
            try:
                self.client.close()
                logger.info("OpenSearch connection closed")
            except Exception as e:
                logger.warning(f"Error closing OpenSearch connection: {str(e)}")
            finally:
                self.client = None


# Global OpenSearch client instance
_opensearch_client: Optional[OpenSearchClient] = None


def get_opensearch_client() -> OpenSearchClient:
    """
    Get or create global OpenSearch client instance
    Implements singleton pattern for connection reuse
    
    Returns:
        OpenSearchClient instance
    """
    global _opensearch_client
    
    if _opensearch_client is None:
        _opensearch_client = OpenSearchClient()
        _opensearch_client.connect()
    
    return _opensearch_client
def initialize_opensearch_client() -> None:
    """
    Initialize global OpenSearch client at startup
    Call this during application startup to establish connection early
    """
    logger.info("Initializing global OpenSearch client")
    get_opensearch_client()
    logger.info("OpenSearch client initialized successfully")





