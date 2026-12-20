from dataclasses import dataclass
import json
from pathlib import Path
from typing import Protocol

import faiss
import numpy as np

from app.rag.embeddings import l2_normalize


@dataclass(frozen=True)
class SearchResult:
    chunk_id: str
    score: float
    rank: int


class VectorStore(Protocol):
    def add(self, ids: list[str], vectors: np.ndarray) -> None:
        ...

    def search(self, query_vector: np.ndarray, top_k: int = 5) -> list[SearchResult]:
        ...

    def count(self) -> int:
        ...


def _prepare_batch_vectors(
    ids: list[str],
    vectors: np.ndarray,
    expected_dim: int,
) -> np.ndarray:
    arr = np.asarray(vectors, dtype=np.float32)
    if arr.ndim != 2:
        raise ValueError(f"Expected 2D vector batch (N, D), got {arr.ndim}D.")
    if len(ids) != arr.shape[0]:
        raise ValueError(
            f"IDs count ({len(ids)}) must match vector batch size ({arr.shape[0]})."
        )
    if arr.shape[1] != expected_dim:
        raise ValueError(
            f"Vector dimension mismatch: expected {expected_dim}, got {arr.shape[1]}."
        )
    if not np.all(np.isfinite(arr)):
        raise ValueError("Vectors contain NaN or Inf values.")
    return np.ascontiguousarray(l2_normalize(arr), dtype=np.float32)


def _prepare_query_vector(query_vector: np.ndarray, expected_dim: int) -> np.ndarray:
    arr = np.asarray(query_vector, dtype=np.float32)
    if arr.ndim != 1:
        raise ValueError(f"Expected 1D query vector (D,), got {arr.ndim}D.")
    if arr.shape[0] != expected_dim:
        raise ValueError(
            f"Query dimension mismatch: expected {expected_dim}, got {arr.shape[0]}."
        )
    if not np.all(np.isfinite(arr)):
        raise ValueError("Query vector contains NaN or Inf values.")
    return l2_normalize(arr)


class NumpyVectorStore:
    """Pure-NumPy exact cosine-similarity vector store (dot product on unit vectors)."""

    def __init__(self, dimension: int) -> None:
        if dimension <= 0:
            raise ValueError("dimension must be greater than 0.")
        self._dimension = dimension
        self._ids: list[str] = []
        self._matrix = np.empty((0, dimension), dtype=np.float32)

    @property
    def dimension(self) -> int:
        return self._dimension

    def add(self, ids: list[str], vectors: np.ndarray) -> None:
        if not ids:
            return
        norm_vecs = _prepare_batch_vectors(ids, vectors, self._dimension)
        self._matrix = np.vstack([self._matrix, norm_vecs]).astype(np.float32)
        self._ids.extend(ids)

    def count(self) -> int:
        return len(self._ids)

    def search(self, query_vector: np.ndarray, top_k: int = 5) -> list[SearchResult]:
        if top_k <= 0:
            raise ValueError("top_k must be greater than 0.")
        q = _prepare_query_vector(query_vector, self._dimension)
        if not self._ids:
            return []

        scores = self._matrix @ q
        k = min(top_k, len(self._ids))
        top_indices = np.argsort(-scores, kind="stable")[:k]
        return [
            SearchResult(
                chunk_id=self._ids[int(idx)],
                score=float(scores[int(idx)]),
                rank=rank,
            )
            for rank, idx in enumerate(top_indices, start=1)
        ]


class FaissVectorStore:
    """FAISS IndexFlatIP vector store with disk save/load persistence."""

    def __init__(self, dimension: int) -> None:
        if dimension <= 0:
            raise ValueError("dimension must be greater than 0.")
        self._dimension = dimension
        self._index: faiss.IndexFlatIP = faiss.IndexFlatIP(dimension)
        self._ids: list[str] = []

    @property
    def dimension(self) -> int:
        return self._dimension

    def add(self, ids: list[str], vectors: np.ndarray) -> None:
        if not ids:
            return
        norm_vecs = _prepare_batch_vectors(ids, vectors, self._dimension)
        self._index.add(norm_vecs)
        self._ids.extend(ids)

    def count(self) -> int:
        return len(self._ids)

    def search(self, query_vector: np.ndarray, top_k: int = 5) -> list[SearchResult]:
        if top_k <= 0:
            raise ValueError("top_k must be greater than 0.")
        q = _prepare_query_vector(query_vector, self._dimension)
        if not self._ids:
            return []

        k = min(top_k, len(self._ids))
        q_batch = np.ascontiguousarray(q.reshape(1, -1), dtype=np.float32)
        scores, indices = self._index.search(q_batch, k)

        results: list[SearchResult] = []
        for rank, (score, idx) in enumerate(zip(scores[0], indices[0]), start=1):
            if idx < 0:
                continue
            results.append(
                SearchResult(
                    chunk_id=self._ids[int(idx)],
                    score=float(score),
                    rank=rank,
                )
            )
        return results

    def save(self, dir_path: str | Path) -> None:
        target = Path(dir_path)
        target.mkdir(parents=True, exist_ok=True)
        faiss.write_index(self._index, str(target / "index.faiss"))
        meta = {"dimension": self._dimension, "ids": self._ids}
        (target / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, dir_path: str | Path) -> "FaissVectorStore":
        source = Path(dir_path)
        meta_path = source / "meta.json"
        index_path = source / "index.faiss"
        if not meta_path.exists() or not index_path.exists():
            raise FileNotFoundError(
                f"Missing FAISS index artifacts in '{source}'."
            )

        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        dimension = int(meta["dimension"])
        ids = list(meta["ids"])
        index = faiss.read_index(str(index_path))

        if index.d != dimension or index.ntotal != len(ids):
            raise ValueError(
                "Corrupted FAISS store metadata: dimension or count mismatch."
            )

        store = cls(dimension=dimension)
        store._index = index
        store._ids = ids
        return store
