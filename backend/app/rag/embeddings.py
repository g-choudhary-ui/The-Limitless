from typing import Any, Protocol

import numpy as np


def l2_normalize(vectors: np.ndarray) -> np.ndarray:
    """Cast vectors to float32 and L2-normalize along the last axis without NaNs."""
    arr = np.asarray(vectors, dtype=np.float32)
    if arr.ndim not in (1, 2):
        raise ValueError(f"Expected 1D or 2D array for L2 normalization, got {arr.ndim}D.")

    if arr.ndim == 1:
        norm = float(np.linalg.norm(arr))
        if norm == 0.0 or not np.isfinite(norm):
            return np.zeros_like(arr, dtype=np.float32)
        return (arr / norm).astype(np.float32)

    if arr.shape[0] == 0:
        return arr

    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    safe_norms = np.where((norms > 0.0) & np.isfinite(norms), norms, 1.0)
    return (arr / safe_norms).astype(np.float32)


class EmbeddingProvider(Protocol):
    @property
    def dimension(self) -> int:
        ...

    def embed_texts(self, texts: list[str]) -> np.ndarray:
        ...

    def embed_query(self, text: str) -> np.ndarray:
        ...


class SentenceTransformerEmbedder:
    """Lazy SentenceTransformer embedder producing L2-normalized float32 vectors."""

    def __init__(
        self,
        model_name: str = "all-MiniLM-L6-v2",
        dimension: int = 384,
    ) -> None:
        self.model_name = model_name
        self._dimension = dimension
        self._model: Any = None

    @property
    def dimension(self) -> int:
        return self._dimension

    def _get_model(self) -> Any:
        if self._model is None:
            from sentence_transformers import SentenceTransformer

            self._model = SentenceTransformer(self.model_name)
            dim_fn = getattr(self._model, "get_embedding_dimension", None) or getattr(
                self._model, "get_sentence_embedding_dimension", None
            )
            detected_dim = dim_fn() if dim_fn is not None else None
            if detected_dim is not None:
                self._dimension = int(detected_dim)
        return self._model

    def embed_texts(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.empty((0, self.dimension), dtype=np.float32)

        model = self._get_model()
        raw = model.encode(texts, convert_to_numpy=True, normalize_embeddings=False)
        return l2_normalize(np.asarray(raw, dtype=np.float32))

    def embed_query(self, text: str) -> np.ndarray:
        model = self._get_model()
        raw = model.encode([text], convert_to_numpy=True, normalize_embeddings=False)
        return l2_normalize(np.asarray(raw[0], dtype=np.float32))
