"""
Embedding generation using sentence-transformers
Loads model from local filesystem for offline operation
"""

import logging
from typing import List, Optional
import torch
from sentence_transformers import SentenceTransformer
from tenacity import retry, stop_after_attempt, wait_exponential

from .config import settings

logger = logging.getLogger(__name__)


class EmbeddingGenerator:
    """
    Manages embedding model loading and generation
    Uses sentence-transformers with local model files
    """
    
    def __init__(self, model_path: Optional[str] = None):
        """
        Initialize embedding generator
        
        Args:
            model_path: Path to sentence-transformers model directory
                       If None, uses settings.model_path
        """
        self.model_path = model_path or settings.model_path
        self.model: Optional[SentenceTransformer] = None
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        
        logger.info(f"Initializing EmbeddingGenerator with model path: {self.model_path}")
        logger.info(f"Using device: {self.device}")
    
    def load_model(self) -> None:
        """
        Load sentence-transformers model from local filesystem
        
        Raises:
            FileNotFoundError: If model path doesn't exist
            RuntimeError: If model loading fails
        """
        try:
            logger.info(f"Loading model from {self.model_path}")
            
            # Verify model path exists
            if not settings.validate_model_path():
                raise FileNotFoundError(
                    f"Model path not found: {self.model_path}. "
                    f"Ensure embedding model is mounted at this location."
                )
            
            # Load model from local path (no internet required)
            self.model = SentenceTransformer(
                self.model_path,
                device=self.device
            )
            
            # Verify embedding dimension matches configuration
            embedding_dim = self.model.get_sentence_embedding_dimension()
            if embedding_dim != settings.embedding_dimension:
                logger.warning(
                    f"Model embedding dimension ({embedding_dim}) differs from "
                    f"configured dimension ({settings.embedding_dimension})"
                )
            
            logger.info(
                f"Model loaded successfully. "
                f"Embedding dimension: {embedding_dim}, "
                f"Max sequence length: {self.model.max_seq_length}"
            )
            
        except FileNotFoundError:
            logger.error(f"Model files not found at {self.model_path}")
            raise
        except Exception as e:
            logger.error(f"Failed to load model: {str(e)}")
            raise RuntimeError(f"Model loading failed: {str(e)}")
    
    def is_loaded(self) -> bool:
        """Check if model is loaded and ready"""
        return self.model is not None
    
    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
        reraise=True
    )
    def generate_embedding(self, text: str) -> List[float]:
        """
        Generate embedding vector for a single text
        
        Args:
            text: Input text to embed
            
        Returns:
            List of floats representing the embedding vector
            
        Raises:
            RuntimeError: If model is not loaded
            ValueError: If text is empty
        """
        if not self.is_loaded():
            raise RuntimeError(
                "Model not loaded. Call load_model() first."
            )
        
        if not text or not text.strip():
            raise ValueError("Text cannot be empty")
        
        try:
            # Generate embedding (returns numpy array)
            embedding = self.model.encode(
                text.strip(),
                convert_to_numpy=True,
                show_progress_bar=False,
                normalize_embeddings=True  # L2 normalization for cosine similarity
            )
            
            # Convert to list for JSON serialization
            return embedding.tolist()
            
        except Exception as e:
            logger.error(f"Embedding generation failed: {str(e)}")
            raise RuntimeError(f"Failed to generate embedding: {str(e)}")
    
    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
        reraise=True
    )
    def generate_embeddings_batch(
        self,
        texts: List[str],
        batch_size: Optional[int] = None
    ) -> List[List[float]]:
        """
        Generate embeddings for multiple texts in batches
        
        Args:
            texts: List of input texts to embed
            batch_size: Batch size for processing (default: settings.batch_size)
            
        Returns:
            List of embedding vectors (one per input text)
            
        Raises:
            RuntimeError: If model is not loaded
            ValueError: If texts list is empty
        """
        if not self.is_loaded():
            raise RuntimeError(
                "Model not loaded. Call load_model() first."
            )
        
        if not texts:
            raise ValueError("Texts list cannot be empty")
        
        # Filter out empty texts
        valid_texts = [t.strip() for t in texts if t and t.strip()]
        if not valid_texts:
            raise ValueError("All texts are empty after stripping whitespace")
        
        batch_size = batch_size or settings.batch_size
        
        try:
            logger.info(f"Generating embeddings for {len(valid_texts)} texts")
            
            # Generate embeddings in batches
            embeddings = self.model.encode(
                valid_texts,
                batch_size=batch_size,
                convert_to_numpy=True,
                show_progress_bar=False,
                normalize_embeddings=True
            )
            
            # Convert to list of lists for JSON serialization
            return [emb.tolist() for emb in embeddings]
            
        except Exception as e:
            logger.error(f"Batch embedding generation failed: {str(e)}")
            raise RuntimeError(f"Failed to generate embeddings: {str(e)}")
    
    def get_model_info(self) -> dict:
        """
        Get information about the loaded model
        
        Returns:
            Dictionary with model metadata
        """
        if not self.is_loaded():
            return {
                "loaded": False,
                "model_path": self.model_path
            }
        
        return {
            "loaded": True,
            "model_path": self.model_path,
            "model_name": self.model_path.split("/")[-1],
            "embedding_dimension": self.model.get_sentence_embedding_dimension(),
            "max_sequence_length": self.model.max_seq_length,
            "device": self.device
        }


# Global embedding generator instance
_embedding_generator: Optional[EmbeddingGenerator] = None


def get_embedding_generator() -> EmbeddingGenerator:
    """
    Get or create global embedding generator instance
    Implements singleton pattern for model reuse
    
    Returns:
        EmbeddingGenerator instance
    """
    global _embedding_generator
    
    if _embedding_generator is None:
        _embedding_generator = EmbeddingGenerator()
        _embedding_generator.load_model()
    
    return _embedding_generator


def initialize_embedding_generator() -> None:
    """
    Initialize global embedding generator at startup
    Call this during application startup to load model early
    """
    logger.info("Initializing global embedding generator")
    get_embedding_generator()
    logger.info("Embedding generator initialized successfully")


