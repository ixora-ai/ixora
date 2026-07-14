"""
Embedding generation using ONNX Runtime (Railway deployment).
Drop-in replacement for embeddings.py — same public interface,
no PyTorch or sentence-transformers dependency.
"""

import logging
from pathlib import Path
from typing import List, Optional

import numpy as np
import onnxruntime as ort
from tenacity import retry, stop_after_attempt, wait_exponential
from tokenizers import Tokenizer

from .config import settings

logger = logging.getLogger(__name__)


def _mean_pool(hidden_states: np.ndarray, attention_mask: np.ndarray) -> np.ndarray:
    """Mean pooling over token embeddings, respecting attention mask."""
    mask_expanded = np.expand_dims(attention_mask, axis=-1).astype(np.float32)
    summed = np.sum(hidden_states * mask_expanded, axis=1)
    counts = np.clip(mask_expanded.sum(axis=1), a_min=1e-9, a_max=None)
    return summed / counts


def _l2_normalize(vectors: np.ndarray) -> np.ndarray:
    """L2-normalize each row."""
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    norms = np.clip(norms, a_min=1e-12, a_max=None)
    return vectors / norms


class EmbeddingGenerator:
    """
    ONNX Runtime embedding generator.
    Same interface as the sentence-transformers version.
    """

    def __init__(self, model_path: Optional[str] = None):
        self.model_path = model_path or settings.model_path
        self.session: Optional[ort.InferenceSession] = None
        self.tokenizer: Optional[Tokenizer] = None
        self.device = "cpu"
        self._embedding_dim: Optional[int] = None
        self._max_seq_length: int = 256

        logger.info(
            f"Initializing EmbeddingGenerator (ONNX) with model path: {self.model_path}"
        )

    def load_model(self) -> None:
        try:
            model_dir = Path(self.model_path)

            if not model_dir.exists():
                raise FileNotFoundError(
                    f"Model path not found: {self.model_path}. "
                    f"Ensure embedding model is mounted at this location."
                )

            onnx_path = model_dir / "model.onnx"
            if not onnx_path.exists():
                raise FileNotFoundError(f"ONNX model not found: {onnx_path}")

            tokenizer_path = model_dir / "tokenizer.json"
            if not tokenizer_path.exists():
                raise FileNotFoundError(f"Tokenizer not found: {tokenizer_path}")

            # Load ONNX session
            sess_options = ort.SessionOptions()
            sess_options.inter_op_num_threads = 2
            sess_options.intra_op_num_threads = 2
            sess_options.graph_optimization_level = (
                ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            )
            self.session = ort.InferenceSession(
                str(onnx_path), sess_options, providers=["CPUExecutionProvider"]
            )

            # Load tokenizer
            self.tokenizer = Tokenizer.from_file(str(tokenizer_path))
            self.tokenizer.enable_truncation(max_length=self._max_seq_length)
            self.tokenizer.enable_padding(length=None)  # dynamic padding per batch

            # Determine embedding dimension from a test run
            test = self._encode_texts(["test"])
            self._embedding_dim = test.shape[1]

            if self._embedding_dim != settings.embedding_dimension:
                logger.warning(
                    f"Model embedding dimension ({self._embedding_dim}) differs from "
                    f"configured dimension ({settings.embedding_dimension})"
                )

            logger.info(
                f"ONNX model loaded. Embedding dimension: {self._embedding_dim}, "
                f"Max sequence length: {self._max_seq_length}"
            )

        except FileNotFoundError:
            logger.error(f"Model files not found at {self.model_path}")
            raise
        except Exception as e:
            logger.error(f"Failed to load model: {str(e)}")
            raise RuntimeError(f"Model loading failed: {str(e)}")

    def is_loaded(self) -> bool:
        return self.session is not None and self.tokenizer is not None

    def _encode_texts(self, texts: List[str]) -> np.ndarray:
        """Tokenize, run ONNX inference, mean-pool, and L2-normalize."""
        encodings = self.tokenizer.encode_batch(texts)

        input_ids = np.array([e.ids for e in encodings], dtype=np.int64)
        attention_mask = np.array([e.attention_mask for e in encodings], dtype=np.int64)
        token_type_ids = np.zeros_like(input_ids)

        outputs = self.session.run(
            None,
            {
                "input_ids": input_ids,
                "attention_mask": attention_mask,
                "token_type_ids": token_type_ids,
            },
        )

        hidden_states = outputs[0]
        pooled = _mean_pool(hidden_states, attention_mask)
        return _l2_normalize(pooled)

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
        reraise=True,
    )
    def generate_embedding(self, text: str) -> List[float]:
        if not self.is_loaded():
            raise RuntimeError("Model not loaded. Call load_model() first.")
        if not text or not text.strip():
            raise ValueError("Text cannot be empty")
        try:
            result = self._encode_texts([text.strip()])
            return result[0].tolist()
        except Exception as e:
            logger.error(f"Embedding generation failed: {str(e)}")
            raise RuntimeError(f"Failed to generate embedding: {str(e)}")

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
        reraise=True,
    )
    def generate_embeddings_batch(
        self, texts: List[str], batch_size: Optional[int] = None
    ) -> List[List[float]]:
        if not self.is_loaded():
            raise RuntimeError("Model not loaded. Call load_model() first.")
        if not texts:
            raise ValueError("Texts list cannot be empty")

        valid_texts = [t.strip() for t in texts if t and t.strip()]
        if not valid_texts:
            raise ValueError("All texts are empty after stripping whitespace")

        batch_size = batch_size or settings.batch_size

        try:
            logger.info(f"Generating embeddings for {len(valid_texts)} texts")
            all_embeddings = []
            for i in range(0, len(valid_texts), batch_size):
                batch = valid_texts[i : i + batch_size]
                all_embeddings.append(self._encode_texts(batch))
            result = np.vstack(all_embeddings)
            return [emb.tolist() for emb in result]
        except Exception as e:
            logger.error(f"Batch embedding generation failed: {str(e)}")
            raise RuntimeError(f"Failed to generate embeddings: {str(e)}")

    def get_model_info(self) -> dict:
        if not self.is_loaded():
            return {"loaded": False, "model_path": self.model_path}
        return {
            "loaded": True,
            "model_path": self.model_path,
            "model_name": self.model_path.split("/")[-1],
            "embedding_dimension": self._embedding_dim,
            "max_sequence_length": self._max_seq_length,
            "device": self.device,
        }


# Global embedding generator instance
_embedding_generator: Optional[EmbeddingGenerator] = None


def get_embedding_generator() -> EmbeddingGenerator:
    global _embedding_generator
    if _embedding_generator is None:
        _embedding_generator = EmbeddingGenerator()
        _embedding_generator.load_model()
    return _embedding_generator


def initialize_embedding_generator() -> None:
    logger.info("Initializing global embedding generator (ONNX)")
    get_embedding_generator()
    logger.info("Embedding generator initialized successfully")
