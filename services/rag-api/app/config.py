"""
Configuration management for RAG API service
Loads settings from environment variables with sensible defaults
"""

import os
from typing import Optional
from pydantic_settings import BaseSettings
from pydantic import Field


class Settings(BaseSettings):
    """Application settings loaded from environment variables"""
    
    # OpenSearch Configuration
    opensearch_host: str = Field(
        default="opensearch",
        description="OpenSearch hostname"
    )
    opensearch_port: int = Field(
        default=9200,
        description="OpenSearch port"
    )
    opensearch_index: str = Field(
        default="ibmi-docs",
        description="OpenSearch index name for documents"
    )
    opensearch_timeout: int = Field(
        default=30,
        description="OpenSearch request timeout in seconds"
    )
    opensearch_max_retries: int = Field(
        default=3,
        description="Maximum number of retry attempts for OpenSearch operations"
    )
    
    # Embedding Model Configuration
    model_path: str = Field(
        default="/models/all-MiniLM-L6-v2",
        description="Path to sentence-transformers model directory"
    )
    embedding_dimension: int = Field(
        default=384,
        description="Dimension of embedding vectors (all-MiniLM-L6-v2 = 384)"
    )
    
    # Retrieval Configuration
    default_top_k: int = Field(
        default=5,
        description="Default number of results to return"
    )
    max_top_k: int = Field(
        default=20,
        description="Maximum allowed number of results"
    )
    min_score: float = Field(
        default=0.0,
        description="Minimum similarity score threshold (0.0 = no filtering)"
    )
    
    # API Configuration
    api_title: str = Field(
        default="iAssist RAG API",
        description="API title for documentation"
    )
    api_version: str = Field(
        default="1.0.0",
        description="API version"
    )
    api_description: str = Field(
        default="Document retrieval API with embedding-based vector search",
        description="API description"
    )
    
    # Logging Configuration
    log_level: str = Field(
        default="INFO",
        description="Logging level (DEBUG, INFO, WARNING, ERROR, CRITICAL)"
    )
    
    # Performance Configuration
    batch_size: int = Field(
        default=32,
        description="Batch size for embedding generation"
    )
    
    class Config:
        """Pydantic configuration"""
        env_file = ".env"
        env_file_encoding = "utf-8"
        case_sensitive = False
    
    @property
    def opensearch_url(self) -> str:
        """Construct full OpenSearch URL"""
        return f"http://{self.opensearch_host}:{self.opensearch_port}"
    
    def validate_model_path(self) -> bool:
        """Check if model path exists"""
        return os.path.exists(self.model_path)


# Global settings instance
settings = Settings()


