"""
Pydantic models for request/response validation
Defines the API contract for the RAG service
"""

from typing import List, Dict, Any, Optional
from pydantic import BaseModel, Field, validator


class RetrieveRequest(BaseModel):
    """Request model for document retrieval"""
    
    query: str = Field(
        ...,
        description="Search query for document retrieval",
        min_length=1,
        max_length=1000,
        example="How do I create a job queue on IBM i?"
    )
    
    top_k: int = Field(
        default=5,
        description="Number of results to return",
        ge=1,
        le=20,
        example=5
    )
    
    @validator('query')
    def validate_query(cls, v):
        """Validate query is not empty or whitespace only"""
        if not v or not v.strip():
            raise ValueError("Query cannot be empty or whitespace only")
        return v.strip()
    
    class Config:
        json_schema_extra = {
            "example": {
                "query": "How do I create a job queue on IBM i?",
                "top_k": 5
            }
        }


class DocumentChunk(BaseModel):
    """Model for a single retrieved document chunk"""
    
    text: str = Field(
        ...,
        description="The text content of the document chunk"
    )
    
    source: str = Field(
        ...,
        description="Source document identifier (e.g., filename, URL)"
    )
    
    doc_id: str = Field(
        ...,
        description="Unique document identifier"
    )
    
    chunk_id: str = Field(
        ...,
        description="Unique chunk identifier within the document"
    )
    
    score: float = Field(
        ...,
        description="Similarity score (higher is more relevant)",
        ge=0.0,
        le=1.0
    )
    
    metadata: Dict[str, Any] = Field(
        default_factory=dict,
        description="Additional metadata about the chunk"
    )
    
    class Config:
        json_schema_extra = {
            "example": {
                "text": "To create a job queue, use the CRTJOBQ command...",
                "source": "ibm-i-work-management.pdf",
                "doc_id": "doc_12345",
                "chunk_id": "chunk_67890",
                "score": 0.87,
                "metadata": {
                    "page": 42,
                    "section": "Work Management",
                    "category": "System Administration"
                }
            }
        }


class RetrieveResponse(BaseModel):
    """Response model for document retrieval"""
    
    query: str = Field(
        ...,
        description="The original search query"
    )
    
    top_k: int = Field(
        ...,
        description="Number of results requested"
    )
    
    results: List[DocumentChunk] = Field(
        ...,
        description="List of retrieved document chunks, ranked by relevance"
    )
    
    total_results: int = Field(
        ...,
        description="Total number of results returned"
    )
    
    class Config:
        json_schema_extra = {
            "example": {
                "query": "How do I create a job queue on IBM i?",
                "top_k": 5,
                "total_results": 5,
                "results": [
                    {
                        "text": "To create a job queue, use the CRTJOBQ command...",
                        "source": "ibm-i-work-management.pdf",
                        "doc_id": "doc_12345",
                        "chunk_id": "chunk_67890",
                        "score": 0.87,
                        "metadata": {
                            "page": 42,
                            "section": "Work Management"
                        }
                    }
                ]
            }
        }


class HealthResponse(BaseModel):
    """Response model for health check endpoint"""
    
    status: str = Field(
        ...,
        description="Overall service status",
        pattern="^(healthy|degraded|unhealthy)$"
    )
    
    opensearch: str = Field(
        ...,
        description="OpenSearch connection status",
        pattern="^(connected|unavailable)$"
    )
    
    model: str = Field(
        ...,
        description="Embedding model status",
        pattern="^(loaded|missing|error)$"
    )
    
    details: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Additional health check details"
    )
    
    class Config:
        json_schema_extra = {
            "example": {
                "status": "healthy",
                "opensearch": "connected",
                "model": "loaded",
                "details": {
                    "opensearch_cluster": "green",
                    "model_name": "all-MiniLM-L6-v2",
                    "embedding_dimension": 384
                }
            }
        }


class ErrorResponse(BaseModel):
    """Response model for error responses"""
    
    error: str = Field(
        ...,
        description="Error type or category"
    )
    
    message: str = Field(
        ...,
        description="Human-readable error message"
    )
    
    details: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Additional error details"
    )
    
    remediation: Optional[str] = Field(
        default=None,
        description="Suggested remediation steps"
    )
    
    class Config:
        json_schema_extra = {
            "example": {
                "error": "OpenSearchConnectionError",
                "message": "Failed to connect to OpenSearch",
                "details": {
                    "host": "opensearch",
                    "port": 9200,
                    "timeout": 30
                },
                "remediation": "Verify OpenSearch is running and accessible"
            }
        }


# ============================================================================
# Phase 0: New Models for RAG API Extensions
# ============================================================================

# 0.1: Headings Search Models
class HeadingsRequest(BaseModel):
    """Request model for headings/TOC search"""
    
    query: str = Field(
        ...,
        description="Search query for document headings",
        min_length=1,
        max_length=500,
        example="Work Management"
    )
    
    top_k: int = Field(
        default=5,
        description="Number of heading results to return",
        ge=1,
        le=10,
        example=5
    )
    
    filters: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Optional filters for heading search"
    )
    
    @validator('query')
    def validate_query(cls, v):
        """Validate query is not empty or whitespace only"""
        if not v or not v.strip():
            raise ValueError("Query cannot be empty or whitespace only")
        return v.strip()


class HeadingResult(BaseModel):
    """Model for a single heading result"""
    
    heading_text: str = Field(
        ...,
        description="The heading text"
    )
    
    heading_path: List[str] = Field(
        ...,
        description="Full path of headings from root to this heading"
    )
    
    level: int = Field(
        ...,
        description="Heading level (1=top level, 2=subsection, etc.)",
        ge=1,
        le=6
    )
    
    doc_id: str = Field(
        ...,
        description="Document identifier"
    )
    
    section_id: str = Field(
        ...,
        description="Section identifier within document"
    )
    
    page: Optional[int] = Field(
        default=None,
        description="Page number if available"
    )
    
    score: float = Field(
        ...,
        description="Relevance score",
        ge=0.0,
        le=1.0
    )


class HeadingsResponse(BaseModel):
    """Response model for headings search"""
    
    query: str = Field(
        ...,
        description="The original search query"
    )
    
    top_k: int = Field(
        ...,
        description="Number of results requested"
    )
    
    results: List[HeadingResult] = Field(
        ...,
        description="List of heading results, ranked by relevance"
    )
    
    total_results: int = Field(
        ...,
        description="Total number of results returned"
    )


# 0.2: Chunk Retrieval Models
class ChunkResponse(BaseModel):
    """Response model for single chunk retrieval"""
    
    chunk_id: str = Field(
        ...,
        description="Unique chunk identifier"
    )
    
    doc_id: str = Field(
        ...,
        description="Document identifier"
    )
    
    text: str = Field(
        ...,
        description="The text content of the chunk"
    )
    
    source: str = Field(
        ...,
        description="Source document identifier"
    )
    
    metadata: Dict[str, Any] = Field(
        default_factory=dict,
        description="Additional metadata about the chunk"
    )


# 0.3: Neighbor Chunks Models
class NeighborChunk(BaseModel):
    """Model for a neighboring chunk"""
    
    position: int = Field(
        ...,
        description="Position relative to center chunk (-2, -1, 0, 1, 2)"
    )
    
    chunk_id: str = Field(
        ...,
        description="Unique chunk identifier"
    )
    
    text: str = Field(
        ...,
        description="The text content of the chunk"
    )
    
    is_center: bool = Field(
        default=False,
        description="Whether this is the center/requested chunk"
    )


class NeighborsResponse(BaseModel):
    """Response model for neighbor chunks"""
    
    center_chunk_id: str = Field(
        ...,
        description="The ID of the center chunk"
    )
    
    window: int = Field(
        ...,
        description="Window size used for neighbor retrieval"
    )
    
    chunks: List[NeighborChunk] = Field(
        ...,
        description="List of chunks including center and neighbors"
    )


# 0.4: Section Retrieval Models
class SectionResponse(BaseModel):
    """Response model for document section retrieval"""
    
    doc_id: str = Field(
        ...,
        description="Document identifier"
    )
    
    section_id: str = Field(
        ...,
        description="Section identifier"
    )
    
    heading: str = Field(
        ...,
        description="Section heading text"
    )
    
    chunks: List[DocumentChunk] = Field(
        ...,
        description="All chunks in the section, ordered"
    )
    
    total_chunks: int = Field(
        ...,
        description="Total number of chunks in section"
    )


# 0.5: Document Outline Models
class OutlineNode(BaseModel):
    """Model for a node in document outline/TOC"""
    
    level: int = Field(
        ...,
        description="Heading level (1=top, 2=sub, etc.)",
        ge=1,
        le=6
    )
    
    heading: str = Field(
        ...,
        description="Heading text"
    )
    
    section_id: str = Field(
        ...,
        description="Section identifier"
    )
    
    page: Optional[int] = Field(
        default=None,
        description="Page number if available"
    )
    
    children: List['OutlineNode'] = Field(
        default_factory=list,
        description="Child outline nodes"
    )


class OutlineResponse(BaseModel):
    """Response model for document outline"""
    
    doc_id: str = Field(
        ...,
        description="Document identifier"
    )
    
    title: str = Field(
        ...,
        description="Document title"
    )
    
    outline: List[OutlineNode] = Field(
        ...,
        description="Hierarchical outline structure"
    )


# 0.6: Document Search Models
class DocumentSearchRequest(BaseModel):
    """Request model for keyword search within document"""
    
    keyword: str = Field(
        ...,
        description="Keyword to search for",
        min_length=1,
        max_length=100,
        example="CRTJOBQ"
    )
    
    top_k: int = Field(
        default=10,
        description="Number of results to return",
        ge=1,
        le=50,
        example=10
    )
    
    @validator('keyword')
    def validate_keyword(cls, v):
        """Validate keyword is not empty or whitespace only"""
        if not v or not v.strip():
            raise ValueError("Keyword cannot be empty or whitespace only")
        return v.strip()


class DocumentSearchResponse(BaseModel):
    """Response model for document keyword search"""
    
    doc_id: str = Field(
        ...,
        description="Document identifier"
    )
    
    keyword: str = Field(
        ...,
        description="The search keyword"
    )
    
    results: List[DocumentChunk] = Field(
        ...,
        description="Matching chunks with context"
    )
    
    total_results: int = Field(
        ...,
        description="Total number of results returned"
    )




# ============================================================================
# Search API Models (Keyword, Hybrid, Advanced)
# ============================================================================

# --- Keyword Search ---

class KeywordSearchRequest(BaseModel):
    """Request model for BM25 keyword search"""

    query: str = Field(
        ...,
        description="Full-text keyword search query",
        min_length=1,
        max_length=1000,
        example="CRTJOBQ command parameters"
    )

    top_k: int = Field(
        default=5,
        description="Number of results to return",
        ge=1,
        le=20,
        example=5
    )

    fields: List[str] = Field(
        default=["text", "title"],
        description="Document fields to search",
        example=["text", "title"]
    )

    boost: Dict[str, float] = Field(
        default_factory=dict,
        description="Per-field boost multipliers (e.g. {'title': 2.0})",
        example={"title": 2.0}
    )

    min_score: float = Field(
        default=0.0,
        description="Minimum BM25 score threshold (0.0 = no filtering)",
        ge=0.0,
        example=0.0
    )

    @validator('query')
    def validate_query(cls, v):
        if not v or not v.strip():
            raise ValueError("Query cannot be empty or whitespace only")
        return v.strip()

    @validator('fields')
    def validate_fields(cls, v):
        if not v:
            raise ValueError("Fields list cannot be empty")
        return v

    class Config:
        json_schema_extra = {
            "example": {
                "query": "CRTJOBQ command parameters",
                "top_k": 5,
                "fields": ["text", "title"],
                "boost": {"title": 2.0},
                "min_score": 0.0
            }
        }


class KeywordSearchResponse(BaseModel):
    """Response model for keyword search"""

    query: str = Field(..., description="The original search query")
    search_type: str = Field(default="keyword", description="Search type identifier")
    top_k: int = Field(..., description="Number of results requested")
    total_results: int = Field(..., description="Total number of results returned")
    results: List[DocumentChunk] = Field(..., description="Ranked document chunks")

    class Config:
        json_schema_extra = {
            "example": {
                "query": "CRTJOBQ command parameters",
                "search_type": "keyword",
                "top_k": 5,
                "total_results": 3,
                "results": []
            }
        }


# --- Hybrid Search ---

class HybridSearchRequest(BaseModel):
    """Request model for hybrid BM25 + semantic search"""

    query: str = Field(
        ...,
        description="Search query used for both keyword and semantic search",
        min_length=1,
        max_length=1000,
        example="job queue management"
    )

    top_k: int = Field(
        default=5,
        description="Number of results to return",
        ge=1,
        le=20,
        example=5
    )

    keyword_weight: float = Field(
        default=0.3,
        description="Weight for BM25 keyword clause (0.0–1.0)",
        ge=0.0,
        le=1.0,
        example=0.3
    )

    semantic_weight: float = Field(
        default=0.7,
        description="Weight for kNN semantic clause (0.0–1.0)",
        ge=0.0,
        le=1.0,
        example=0.7
    )

    @validator('query')
    def validate_query(cls, v):
        if not v or not v.strip():
            raise ValueError("Query cannot be empty or whitespace only")
        return v.strip()

    @validator('semantic_weight')
    def validate_weights(cls, semantic_weight, values):
        keyword_weight = values.get('keyword_weight', 0.3)
        total = keyword_weight + semantic_weight
        if total <= 0:
            raise ValueError("keyword_weight + semantic_weight must be greater than 0")
        return semantic_weight

    class Config:
        json_schema_extra = {
            "example": {
                "query": "job queue management",
                "top_k": 5,
                "keyword_weight": 0.3,
                "semantic_weight": 0.7
            }
        }


class HybridSearchResponse(BaseModel):
    """Response model for hybrid search"""

    query: str = Field(..., description="The original search query")
    search_type: str = Field(default="hybrid", description="Search type identifier")
    top_k: int = Field(..., description="Number of results requested")
    keyword_weight: float = Field(..., description="Weight used for BM25 clause")
    semantic_weight: float = Field(..., description="Weight used for kNN clause")
    total_results: int = Field(..., description="Total number of results returned")
    results: List[DocumentChunk] = Field(..., description="Ranked document chunks")

    class Config:
        json_schema_extra = {
            "example": {
                "query": "job queue management",
                "search_type": "hybrid",
                "top_k": 5,
                "keyword_weight": 0.3,
                "semantic_weight": 0.7,
                "total_results": 5,
                "results": []
            }
        }


# --- Advanced / Template Search ---

class AdvancedSearchRequest(BaseModel):
    """
    Request model for agent-controlled search via Mustache templates.

    Provide either:
    - ``template_id``: ID of a stored OpenSearch search template
    - ``source``: Inline Mustache template string

    At least one must be provided.
    """

    template_id: Optional[str] = Field(
        default=None,
        description="ID of a stored OpenSearch Mustache search template",
        example="ibmi_keyword_search"
    )

    source: Optional[str] = Field(
        default=None,
        description="Inline Mustache template string",
        example="{\"query\":{\"match\":{\"text\":\"{{query_text}}\"}},\"size\":\"{{top_k}}\"}"
    )

    params: Dict[str, Any] = Field(
        default_factory=dict,
        description="Parameters to inject into the Mustache template",
        example={"query_text": "CRTJOBQ", "top_k": 5}
    )

    @validator('source', always=True)
    def validate_template_source(cls, source, values):
        template_id = values.get('template_id')
        if not template_id and not source:
            raise ValueError(
                "At least one of 'template_id' or 'source' must be provided"
            )
        return source

    class Config:
        json_schema_extra = {
            "example": {
                "source": "{\"query\":{\"match\":{\"text\":\"{{query_text}}\"}},\"size\":\"{{top_k}}\"}",
                "params": {"query_text": "CRTJOBQ", "top_k": 5}
            }
        }


class AdvancedSearchResponse(BaseModel):
    """Response model for advanced template-based search"""

    search_type: str = Field(default="advanced", description="Search type identifier")
    template_id: Optional[str] = Field(
        default=None,
        description="ID of the stored template used (if any)"
    )
    params: Dict[str, Any] = Field(
        default_factory=dict,
        description="Parameters that were injected into the template"
    )
    total_results: int = Field(..., description="Total number of results returned")
    results: List[DocumentChunk] = Field(..., description="Ranked document chunks")

    class Config:
        json_schema_extra = {
            "example": {
                "search_type": "advanced",
                "template_id": None,
                "params": {"query_text": "CRTJOBQ", "top_k": 5},
                "total_results": 3,
                "results": []
            }
        }
