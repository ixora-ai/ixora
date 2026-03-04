"""
Main FastAPI application for RAG API service
Provides document retrieval endpoints with embedding-based vector search
"""

import logging
from contextlib import asynccontextmanager
from typing import Dict, Any

from fastapi import FastAPI, HTTPException, status
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from .config import settings
from .models import (
    RetrieveRequest,
    RetrieveResponse,
    HealthResponse,
    ErrorResponse,
    DocumentChunk,
    HeadingsRequest,
    HeadingsResponse,
    HeadingResult,
    ChunkResponse,
    NeighborsResponse,
    NeighborChunk,
    SectionResponse,
    OutlineResponse,
    OutlineNode,
    DocumentSearchRequest,
    DocumentSearchResponse,
    KeywordSearchRequest,
    KeywordSearchResponse,
    HybridSearchRequest,
    HybridSearchResponse,
    AdvancedSearchRequest,
    AdvancedSearchResponse,
)
from .embeddings import initialize_embedding_generator, get_embedding_generator
from .retrieval import initialize_opensearch_client, get_opensearch_client

# Configure logging
logging.basicConfig(
    level=getattr(logging, settings.log_level.upper()),
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application lifespan manager
    Handles startup and shutdown events
    """
    # Startup
    logger.info("Starting RAG API service")
    logger.info(f"Configuration: {settings.opensearch_url}, index={settings.opensearch_index}")
    
    try:
        # Initialize embedding generator
        logger.info("Initializing embedding generator...")
        initialize_embedding_generator()
        logger.info("Embedding generator ready")
        
        # Initialize OpenSearch client
        logger.info("Initializing OpenSearch client...")
        initialize_opensearch_client()
        logger.info("OpenSearch client ready")
        
        logger.info("RAG API service started successfully")
        
    except Exception as e:
        logger.error(f"Failed to initialize service: {str(e)}")
        raise
    
    yield
    
    # Shutdown
    logger.info("Shutting down RAG API service")
    try:
        client = get_opensearch_client()
        client.close()
    except Exception as e:
        logger.warning(f"Error during shutdown: {str(e)}")
    logger.info("RAG API service stopped")


# Create FastAPI application
app = FastAPI(
    title=settings.api_title,
    version=settings.api_version,
    description=settings.api_description,
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json"
)

# Add CORS middleware (configure as needed)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Configure appropriately for production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get(
    "/health",
    response_model=HealthResponse,
    summary="Health Check",
    description="Check the health status of the RAG API service and its dependencies",
    tags=["Health"]
)
async def health_check() -> HealthResponse:
    """
    Health check endpoint
    
    Returns service status and dependency health
    """
    try:
        # Check embedding model
        embedding_gen = get_embedding_generator()
        model_status = "loaded" if embedding_gen.is_loaded() else "missing"
        model_info = embedding_gen.get_model_info()
        
        # Check OpenSearch connection
        opensearch_client = get_opensearch_client()
        opensearch_status = "connected" if opensearch_client.is_connected() else "unavailable"
        
        # Determine overall status
        if model_status == "loaded" and opensearch_status == "connected":
            overall_status = "healthy"
        elif model_status == "loaded" or opensearch_status == "connected":
            overall_status = "degraded"
        else:
            overall_status = "unhealthy"
        
        # Get additional details
        details = {
            "model_info": model_info,
            "opensearch_url": settings.opensearch_url,
            "index_name": settings.opensearch_index
        }
        
        # Add cluster health if connected
        if opensearch_status == "connected":
            try:
                cluster_health = opensearch_client.get_cluster_health()
                details["opensearch_cluster"] = cluster_health
                
                # Add index stats if index exists
                if opensearch_client.index_exists():
                    index_stats = opensearch_client.get_index_stats()
                    details["index_stats"] = index_stats
                else:
                    details["index_exists"] = False
                    
            except Exception as e:
                logger.warning(f"Failed to get OpenSearch details: {str(e)}")
                details["opensearch_error"] = str(e)
        
        return HealthResponse(
            status=overall_status,
            opensearch=opensearch_status,
            model=model_status,
            details=details
        )
        
    except Exception as e:
        logger.error(f"Health check failed: {str(e)}")
        return HealthResponse(
            status="unhealthy",
            opensearch="unavailable",
            model="error",
            details={"error": str(e)}
        )


@app.post(
    "/retrieve",
    response_model=RetrieveResponse,
    summary="Retrieve Documents",
    description="Retrieve relevant document chunks using vector similarity search",
    tags=["Retrieval"],
    responses={
        200: {
            "description": "Successful retrieval",
            "model": RetrieveResponse
        },
        400: {
            "description": "Invalid request",
            "model": ErrorResponse
        },
        500: {
            "description": "Internal server error",
            "model": ErrorResponse
        },
        503: {
            "description": "Service unavailable",
            "model": ErrorResponse
        }
    }
)
async def retrieve_documents(request: RetrieveRequest) -> RetrieveResponse:
    """
    Retrieve relevant document chunks for a query
    
    This endpoint:
    1. Generates an embedding vector for the query text
    2. Performs kNN vector similarity search in OpenSearch
    3. Returns ranked document chunks with metadata
    
    Args:
        request: RetrieveRequest with query and top_k
        
    Returns:
        RetrieveResponse with ranked document chunks
        
    Raises:
        HTTPException: On various error conditions
    """
    try:
        logger.info(f"Retrieve request: query='{request.query[:50]}...', top_k={request.top_k}")
        
        # Get embedding generator
        embedding_gen = get_embedding_generator()
        if not embedding_gen.is_loaded():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error": "ModelNotLoaded",
                    "message": "Embedding model is not loaded",
                    "remediation": "Wait for model to load or check service logs"
                }
            )
        
        # Get OpenSearch client
        opensearch_client = get_opensearch_client()
        if not opensearch_client.is_connected():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error": "OpenSearchUnavailable",
                    "message": "OpenSearch is not available",
                    "remediation": "Verify OpenSearch is running and accessible"
                }
            )
        
        # Check if index exists
        if not opensearch_client.index_exists():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error": "IndexNotFound",
                    "message": f"Index '{settings.opensearch_index}' does not exist",
                    "remediation": "Ensure snapshot has been restored successfully"
                }
            )
        
        # Generate query embedding
        try:
            logger.info("Generating query embedding")
            query_vector = embedding_gen.generate_embedding(request.query)
            logger.info(f"Generated embedding with dimension {len(query_vector)}")
        except Exception as e:
            logger.error(f"Embedding generation failed: {str(e)}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={
                    "error": "EmbeddingGenerationFailed",
                    "message": f"Failed to generate query embedding: {str(e)}",
                    "remediation": "Check if query text is valid"
                }
            )
        
        # Perform vector search
        try:
            logger.info("Performing vector search")
            results = opensearch_client.search_similar(
                query_vector=query_vector,
                top_k=request.top_k,
                min_score=settings.min_score
            )
            logger.info(f"Retrieved {len(results)} results")
        except Exception as e:
            logger.error(f"Vector search failed: {str(e)}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={
                    "error": "SearchFailed",
                    "message": f"Vector search failed: {str(e)}",
                    "remediation": "Check OpenSearch logs for details"
                }
            )
        
        # Build response
        response = RetrieveResponse(
            query=request.query,
            top_k=request.top_k,
            results=results,
            total_results=len(results)
        )
        
        logger.info(f"Retrieve request completed successfully: {len(results)} results")
        return response
        
    except HTTPException:
        # Re-raise HTTP exceptions
        raise
    except Exception as e:
        # Catch any unexpected errors
        logger.error(f"Unexpected error in retrieve endpoint: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": "InternalServerError",
                "message": f"An unexpected error occurred: {str(e)}",
                "remediation": "Check service logs for details"
            }
        )


# ============================================================================
# Phase 0: New RAG API Endpoints
# ============================================================================

@app.post(
    "/headings",
    response_model=HeadingsResponse,
    summary="Search Document Headings",
    description="Search document headings/table of contents for quick navigation",
    tags=["Retrieval"],
    responses={
        200: {"description": "Successful heading search", "model": HeadingsResponse},
        400: {"description": "Invalid request", "model": ErrorResponse},
        503: {"description": "Service unavailable", "model": ErrorResponse}
    }
)
async def search_headings(request: HeadingsRequest) -> HeadingsResponse:
    """
    Search document headings/table of contents
    
    This endpoint searches heading metadata for quick document navigation
    and discovery. Useful for finding relevant sections before retrieving
    full content.
    
    Args:
        request: HeadingsRequest with query and filters
        
    Returns:
        HeadingsResponse with ranked heading results
    """
    try:
        logger.info(f"Headings search: query='{request.query[:50]}...', top_k={request.top_k}")
        
        opensearch_client = get_opensearch_client()
        if not opensearch_client.is_connected():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error": "OpenSearchUnavailable",
                    "message": "OpenSearch is not available"
                }
            )
        
        results = opensearch_client.search_headings(
            query=request.query,
            top_k=request.top_k,
            filters=request.filters
        )
        
        heading_results = [HeadingResult(**r) for r in results]
        
        return HeadingsResponse(
            query=request.query,
            top_k=request.top_k,
            results=heading_results,
            total_results=len(heading_results)
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Headings search failed: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": "HeadingsSearchFailed",
                "message": f"Headings search failed: {str(e)}"
            }
        )


@app.get(
    "/chunk/{chunk_id}",
    response_model=ChunkResponse,
    summary="Get Chunk by ID",
    description="Retrieve a specific document chunk by its unique identifier",
    tags=["Retrieval"],
    responses={
        200: {"description": "Chunk found", "model": ChunkResponse},
        404: {"description": "Chunk not found", "model": ErrorResponse},
        503: {"description": "Service unavailable", "model": ErrorResponse}
    }
)
async def get_chunk(chunk_id: str) -> ChunkResponse:
    """
    Retrieve a specific document chunk by ID
    
    Args:
        chunk_id: Unique chunk identifier
        
    Returns:
        ChunkResponse with chunk data
    """
    try:
        logger.info(f"Get chunk: chunk_id={chunk_id}")
        
        opensearch_client = get_opensearch_client()
        if not opensearch_client.is_connected():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error": "OpenSearchUnavailable",
                    "message": "OpenSearch is not available"
                }
            )
        
        chunk_data = opensearch_client.get_chunk_by_id(chunk_id)
        
        if not chunk_data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={
                    "error": "ChunkNotFound",
                    "message": f"Chunk {chunk_id} not found"
                }
            )
        
        return ChunkResponse(**chunk_data)
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Get chunk failed: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": "ChunkRetrievalFailed",
                "message": f"Chunk retrieval failed: {str(e)}"
            }
        )


@app.get(
    "/chunk/{chunk_id}/neighbors",
    response_model=NeighborsResponse,
    summary="Get Neighbor Chunks",
    description="Get surrounding chunks for context expansion",
    tags=["Retrieval"],
    responses={
        200: {"description": "Neighbors found", "model": NeighborsResponse},
        404: {"description": "Chunk not found", "model": ErrorResponse},
        503: {"description": "Service unavailable", "model": ErrorResponse}
    }
)
async def get_neighbors(chunk_id: str, window: int = 2) -> NeighborsResponse:
    """
    Get surrounding chunks for context expansion
    
    Args:
        chunk_id: Center chunk identifier
        window: Number of chunks before/after (default: 2)
        
    Returns:
        NeighborsResponse with center and neighbor chunks
    """
    try:
        logger.info(f"Get neighbors: chunk_id={chunk_id}, window={window}")
        
        opensearch_client = get_opensearch_client()
        if not opensearch_client.is_connected():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error": "OpenSearchUnavailable",
                    "message": "OpenSearch is not available"
                }
            )
        
        neighbors = opensearch_client.get_neighbor_chunks(chunk_id, window)
        
        neighbor_chunks = [NeighborChunk(**n) for n in neighbors]
        
        return NeighborsResponse(
            center_chunk_id=chunk_id,
            window=window,
            chunks=neighbor_chunks
        )
        
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "error": "ChunkNotFound",
                "message": str(e)
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Get neighbors failed: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": "NeighborRetrievalFailed",
                "message": f"Neighbor retrieval failed: {str(e)}"
            }
        )


@app.get(
    "/document/{doc_id}/section/{section_id}",
    response_model=SectionResponse,
    summary="Get Document Section",
    description="Retrieve all chunks in a document section",
    tags=["Retrieval"],
    responses={
        200: {"description": "Section found", "model": SectionResponse},
        404: {"description": "Section not found", "model": ErrorResponse},
        503: {"description": "Service unavailable", "model": ErrorResponse}
    }
)
async def get_section(doc_id: str, section_id: str) -> SectionResponse:
    """
    Retrieve all chunks in a document section
    
    Args:
        doc_id: Document identifier
        section_id: Section identifier
        
    Returns:
        SectionResponse with all section chunks
    """
    try:
        logger.info(f"Get section: doc_id={doc_id}, section_id={section_id}")
        
        opensearch_client = get_opensearch_client()
        if not opensearch_client.is_connected():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error": "OpenSearchUnavailable",
                    "message": "OpenSearch is not available"
                }
            )
        
        section_data = opensearch_client.get_document_section(doc_id, section_id)
        
        # Convert chunks to DocumentChunk objects
        chunks = [DocumentChunk(**c) for c in section_data["chunks"]]
        
        return SectionResponse(
            doc_id=section_data["doc_id"],
            section_id=section_data["section_id"],
            heading=section_data["heading"],
            chunks=chunks,
            total_chunks=section_data["total_chunks"]
        )
        
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "error": "SectionNotFound",
                "message": str(e)
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Get section failed: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": "SectionRetrievalFailed",
                "message": f"Section retrieval failed: {str(e)}"
            }
        )


@app.get(
    "/document/{doc_id}/outline",
    response_model=OutlineResponse,
    summary="Get Document Outline",
    description="Get hierarchical outline/table of contents for a document",
    tags=["Retrieval"],
    responses={
        200: {"description": "Outline found", "model": OutlineResponse},
        404: {"description": "Document not found", "model": ErrorResponse},
        503: {"description": "Service unavailable", "model": ErrorResponse}
    }
)
async def get_outline(doc_id: str) -> OutlineResponse:
    """
    Get hierarchical outline/table of contents for a document
    
    Args:
        doc_id: Document identifier
        
    Returns:
        OutlineResponse with hierarchical structure
    """
    try:
        logger.info(f"Get outline: doc_id={doc_id}")
        
        opensearch_client = get_opensearch_client()
        if not opensearch_client.is_connected():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error": "OpenSearchUnavailable",
                    "message": "OpenSearch is not available"
                }
            )
        
        outline_data = opensearch_client.get_document_outline(doc_id)
        
        # Convert outline nodes recursively
        def convert_nodes(nodes):
            return [OutlineNode(**{**n, "children": convert_nodes(n["children"])}) for n in nodes]
        
        outline_nodes = convert_nodes(outline_data["outline"])
        
        return OutlineResponse(
            doc_id=outline_data["doc_id"],
            title=outline_data["title"],
            outline=outline_nodes
        )
        
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "error": "DocumentNotFound",
                "message": str(e)
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Get outline failed: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": "OutlineRetrievalFailed",
                "message": f"Outline retrieval failed: {str(e)}"
            }
        )


@app.post(
    "/document/{doc_id}/search",
    response_model=DocumentSearchResponse,
    summary="Search Within Document",
    description="Search for exact keyword matches within a specific document",
    tags=["Retrieval"],
    responses={
        200: {"description": "Search completed", "model": DocumentSearchResponse},
        400: {"description": "Invalid request", "model": ErrorResponse},
        503: {"description": "Service unavailable", "model": ErrorResponse}
    }
)
async def search_in_document(doc_id: str, request: DocumentSearchRequest) -> DocumentSearchResponse:
    """
    Search for keyword within a specific document
    
    Args:
        doc_id: Document identifier
        request: DocumentSearchRequest with keyword
        
    Returns:
        DocumentSearchResponse with matching chunks
    """
    try:
        logger.info(f"Document search: doc_id={doc_id}, keyword='{request.keyword}'")
        
        opensearch_client = get_opensearch_client()
        if not opensearch_client.is_connected():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error": "OpenSearchUnavailable",
                    "message": "OpenSearch is not available"
                }
            )
        
        results = opensearch_client.search_in_document(
            doc_id=doc_id,
            keyword=request.keyword,
            top_k=request.top_k
        )
        
        chunks = [DocumentChunk(**r) for r in results]
        
        return DocumentSearchResponse(
            doc_id=doc_id,
            keyword=request.keyword,
            results=chunks,
            total_results=len(chunks)
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Document search failed: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": "DocumentSearchFailed",
                "message": f"Document search failed: {str(e)}"
            }
        )


# ============================================================================
# Search Endpoints (Keyword, Hybrid, Advanced)
# ============================================================================

@app.post(
    "/search/keyword",
    response_model=KeywordSearchResponse,
    summary="Keyword Search",
    description=(
        "Full-text BM25 keyword search across document chunks. "
        "No embeddings are generated — this is pure lexical matching using "
        "OpenSearch's multi_match query. Supports per-field boosting."
    ),
    tags=["Search"],
    responses={
        200: {"description": "Successful keyword search", "model": KeywordSearchResponse},
        400: {"description": "Invalid request", "model": ErrorResponse},
        503: {"description": "Service unavailable", "model": ErrorResponse},
    }
)
async def keyword_search(request: KeywordSearchRequest) -> KeywordSearchResponse:
    """
    BM25 full-text keyword search.

    Uses OpenSearch's ``multi_match`` query across the specified fields.
    Results are ranked by BM25 relevance score.

    Args:
        request: KeywordSearchRequest with query, fields, boost, and top_k

    Returns:
        KeywordSearchResponse with ranked document chunks
    """
    try:
        logger.info(
            f"Keyword search: query='{request.query[:50]}', top_k={request.top_k}, "
            f"fields={request.fields}"
        )

        opensearch_client = get_opensearch_client()
        if not opensearch_client.is_connected():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error": "OpenSearchUnavailable",
                    "message": "OpenSearch is not available",
                    "remediation": "Verify OpenSearch is running and accessible"
                }
            )

        if not opensearch_client.index_exists():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error": "IndexNotFound",
                    "message": f"Index '{settings.opensearch_index}' does not exist",
                    "remediation": "Ensure snapshot has been restored successfully"
                }
            )

        results = opensearch_client.search_keyword(
            query=request.query,
            top_k=request.top_k,
            fields=request.fields,
            boost=request.boost,
            min_score=request.min_score
        )

        logger.info(f"Keyword search completed: {len(results)} results")
        return KeywordSearchResponse(
            query=request.query,
            search_type="keyword",
            top_k=request.top_k,
            total_results=len(results),
            results=results
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Keyword search endpoint error: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": "KeywordSearchFailed",
                "message": f"Keyword search failed: {str(e)}",
                "remediation": "Check service logs for details"
            }
        )


@app.post(
    "/search/hybrid",
    response_model=HybridSearchResponse,
    summary="Hybrid Search",
    description=(
        "Hybrid BM25 + semantic (kNN) search. Combines keyword matching with "
        "vector similarity using OpenSearch's hybrid query type and a "
        "normalization pipeline (min_max + arithmetic_mean). "
        "Caller controls the relative weight of each clause."
    ),
    tags=["Search"],
    responses={
        200: {"description": "Successful hybrid search", "model": HybridSearchResponse},
        400: {"description": "Invalid request", "model": ErrorResponse},
        503: {"description": "Service unavailable", "model": ErrorResponse},
    }
)
async def hybrid_search(request: HybridSearchRequest) -> HybridSearchResponse:
    """
    Hybrid BM25 + kNN search with score normalisation.

    This endpoint:
    1. Generates a query embedding (same model as ``/retrieve``)
    2. Configures the ``nlp-search-pipeline`` with the requested weights
    3. Executes a ``hybrid`` query combining ``match`` + ``knn`` clauses
    4. Returns results ranked by the normalised combined score

    Args:
        request: HybridSearchRequest with query, weights, and top_k

    Returns:
        HybridSearchResponse with ranked document chunks
    """
    try:
        logger.info(
            f"Hybrid search: query='{request.query[:50]}', top_k={request.top_k}, "
            f"keyword_weight={request.keyword_weight}, "
            f"semantic_weight={request.semantic_weight}"
        )

        # Check embedding model
        embedding_gen = get_embedding_generator()
        if not embedding_gen.is_loaded():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error": "ModelNotLoaded",
                    "message": "Embedding model is not loaded",
                    "remediation": "Wait for model to load or check service logs"
                }
            )

        opensearch_client = get_opensearch_client()
        if not opensearch_client.is_connected():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error": "OpenSearchUnavailable",
                    "message": "OpenSearch is not available",
                    "remediation": "Verify OpenSearch is running and accessible"
                }
            )

        if not opensearch_client.index_exists():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error": "IndexNotFound",
                    "message": f"Index '{settings.opensearch_index}' does not exist",
                    "remediation": "Ensure snapshot has been restored successfully"
                }
            )

        # Generate query embedding
        try:
            query_vector = embedding_gen.generate_embedding(request.query)
            logger.info(f"Generated embedding with dimension {len(query_vector)}")
        except Exception as e:
            logger.error(f"Embedding generation failed: {str(e)}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={
                    "error": "EmbeddingGenerationFailed",
                    "message": f"Failed to generate query embedding: {str(e)}",
                    "remediation": "Check if query text is valid"
                }
            )

        results = opensearch_client.search_hybrid(
            query=request.query,
            query_vector=query_vector,
            top_k=request.top_k,
            keyword_weight=request.keyword_weight,
            semantic_weight=request.semantic_weight
        )

        logger.info(f"Hybrid search completed: {len(results)} results")
        return HybridSearchResponse(
            query=request.query,
            search_type="hybrid",
            top_k=request.top_k,
            keyword_weight=request.keyword_weight,
            semantic_weight=request.semantic_weight,
            total_results=len(results),
            results=results
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Hybrid search endpoint error: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": "HybridSearchFailed",
                "message": f"Hybrid search failed: {str(e)}",
                "remediation": "Check service logs for details"
            }
        )


@app.post(
    "/search/advanced",
    response_model=AdvancedSearchResponse,
    summary="Advanced Template Search",
    description=(
        "Agent-controlled search via OpenSearch Mustache search templates. "
        "Provide either a stored template ID or an inline Mustache template "
        "string, plus the parameters to inject. Supports the full Mustache "
        "syntax: variable substitution, conditionals, loops, join, toJson."
    ),
    tags=["Search"],
    responses={
        200: {"description": "Successful template search", "model": AdvancedSearchResponse},
        400: {"description": "Invalid request", "model": ErrorResponse},
        503: {"description": "Service unavailable", "model": ErrorResponse},
    }
)
async def advanced_search(request: AdvancedSearchRequest) -> AdvancedSearchResponse:
    """
    Advanced search using OpenSearch Mustache search templates.

    Gives the agent full control over the query shape. Either reference a
    stored template by ``template_id`` or supply an inline ``source`` template.

    Example inline template::

        source: '{"query":{"match":{"text":"{{q}}"}}, "size": {{n}} }'
        params: {"q": "CRTJOBQ", "n": 5}

    Args:
        request: AdvancedSearchRequest with template_id/source and params

    Returns:
        AdvancedSearchResponse with ranked document chunks
    """
    try:
        logger.info(
            f"Advanced template search: template_id={request.template_id!r}, "
            f"params_keys={list(request.params.keys())}"
        )

        opensearch_client = get_opensearch_client()
        if not opensearch_client.is_connected():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error": "OpenSearchUnavailable",
                    "message": "OpenSearch is not available",
                    "remediation": "Verify OpenSearch is running and accessible"
                }
            )

        if not opensearch_client.index_exists():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error": "IndexNotFound",
                    "message": f"Index '{settings.opensearch_index}' does not exist",
                    "remediation": "Ensure snapshot has been restored successfully"
                }
            )

        results = opensearch_client.search_advanced_template(
            params=request.params,
            template_id=request.template_id,
            source=request.source
        )

        logger.info(f"Advanced template search completed: {len(results)} results")
        return AdvancedSearchResponse(
            search_type="advanced",
            template_id=request.template_id,
            params=request.params,
            total_results=len(results),
            results=results
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Advanced search endpoint error: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": "AdvancedSearchFailed",
                "message": f"Advanced template search failed: {str(e)}",
                "remediation": "Check template syntax and parameter names"
            }
        )


@app.get(
    "/",
    summary="Root Endpoint",
    description="API information and links",
    tags=["Info"]
)
async def root() -> Dict[str, Any]:
    """
    Root endpoint with API information
    """
    return {
        "service": settings.api_title,
        "version": settings.api_version,
        "description": settings.api_description,
        "endpoints": {
            "health": "/health",
            "retrieve": "/retrieve",
            "headings": "/headings",
            "chunk": "/chunk/{chunk_id}",
            "neighbors": "/chunk/{chunk_id}/neighbors",
            "section": "/document/{doc_id}/section/{section_id}",
            "outline": "/document/{doc_id}/outline",
            "document_search": "/document/{doc_id}/search",
            "search_keyword": "/search/keyword",
            "search_hybrid": "/search/hybrid",
            "search_advanced": "/search/advanced",
            "docs": "/docs",
            "redoc": "/redoc",
            "openapi": "/openapi.json"
        },
        "status": "operational"
    }


# Custom exception handler for better error responses
@app.exception_handler(HTTPException)
async def http_exception_handler(request, exc: HTTPException):
    """Custom handler for HTTP exceptions"""
    return JSONResponse(
        status_code=exc.status_code,
        content=exc.detail if isinstance(exc.detail, dict) else {
            "error": "HTTPException",
            "message": str(exc.detail)
        }
    )


@app.exception_handler(Exception)
async def general_exception_handler(request, exc: Exception):
    """Custom handler for unexpected exceptions"""
    logger.error(f"Unhandled exception: {str(exc)}", exc_info=True)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "error": "InternalServerError",
            "message": "An unexpected error occurred",
            "remediation": "Check service logs for details"
        }
    )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8000,
        log_level=settings.log_level.lower(),
        reload=False
    )


