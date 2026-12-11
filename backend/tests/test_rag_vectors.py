from pathlib import Path

import numpy as np
import pytest

from app.rag.embeddings import l2_normalize
from app.rag.vector_store import FaissVectorStore, NumpyVectorStore


def test_l2_normalize_unit_norms_and_zero_guard() -> None:
    """l2_normalize produces float32 unit norms and keeps zero vectors NaN-free."""
    vec_1d = np.array([3.0, 4.0], dtype=np.float64)
    norm_1d = l2_normalize(vec_1d)
    assert norm_1d.dtype == np.float32
    assert np.isclose(np.linalg.norm(norm_1d), 1.0, atol=1e-6)
    assert np.allclose(norm_1d, [0.6, 0.8], atol=1e-6)

    zero_1d = l2_normalize(np.array([0.0, 0.0, 0.0]))
    assert not np.any(np.isnan(zero_1d))
    assert np.allclose(zero_1d, [0.0, 0.0, 0.0])

    batch_2d = np.array([[3.0, 4.0, 0.0], [0.0, 0.0, 0.0], [1.0, 1.0, 1.0]], dtype=np.float32)
    norm_2d = l2_normalize(batch_2d)
    assert norm_2d.dtype == np.float32
    assert not np.any(np.isnan(norm_2d))
    assert np.isclose(np.linalg.norm(norm_2d[0]), 1.0, atol=1e-6)
    assert np.allclose(norm_2d[1], [0.0, 0.0, 0.0])
    assert np.isclose(np.linalg.norm(norm_2d[2]), 1.0, atol=1e-6)

    with pytest.raises(ValueError):
        l2_normalize(np.zeros((2, 2, 2), dtype=np.float32))


@pytest.mark.parametrize("store_cls", [NumpyVectorStore, FaissVectorStore])
def test_manual_cosine_similarity_exact(store_cls) -> None:
    """Identical, orthogonal, and opposite vectors yield exact 1.0, 0.0, and -1.0 scores."""
    store = store_cls(dimension=3)
    ids = ["identical", "orthogonal", "opposite"]
    # Include unnormalized magnitudes to confirm store normalizes inputs cleanly.
    vectors = np.array(
        [
            [5.0, 0.0, 0.0],
            [0.0, 2.0, 0.0],
            [-3.0, 0.0, 0.0],
        ],
        dtype=np.float32,
    )
    store.add(ids, vectors)

    results = store.search(np.array([2.0, 0.0, 0.0], dtype=np.float32), top_k=3)
    assert [r.chunk_id for r in results] == ["identical", "orthogonal", "opposite"]
    assert [r.rank for r in results] == [1, 2, 3]
    assert np.isclose(results[0].score, 1.0, atol=1e-5)
    assert np.isclose(results[1].score, 0.0, atol=1e-5)
    assert np.isclose(results[2].score, -1.0, atol=1e-5)


def test_numpy_and_faiss_parity_on_random_vectors() -> None:
    """NumpyVectorStore and FaissVectorStore return identical rankings and scores within 1e-5."""
    rng = np.random.default_rng(42)
    dim = 32
    num_vecs = 20
    ids = [f"c_{i}" for i in range(num_vecs)]
    vectors = rng.normal(size=(num_vecs, dim)).astype(np.float32)
    query = rng.normal(size=(dim,)).astype(np.float32)

    np_store = NumpyVectorStore(dimension=dim)
    faiss_store = FaissVectorStore(dimension=dim)
    np_store.add(ids, vectors)
    faiss_store.add(ids, vectors)

    assert np_store.count() == faiss_store.count() == num_vecs

    np_res = np_store.search(query, top_k=5)
    faiss_res = faiss_store.search(query, top_k=5)

    assert [r.chunk_id for r in np_res] == [r.chunk_id for r in faiss_res]
    assert [r.rank for r in np_res] == [r.rank for r in faiss_res] == [1, 2, 3, 4, 5]
    for r_np, r_faiss in zip(np_res, faiss_res):
        assert abs(r_np.score - r_faiss.score) < 1e-5


@pytest.mark.parametrize("store_cls", [NumpyVectorStore, FaissVectorStore])
def test_dimension_mismatch_empty_store_and_topk_clamping(store_cls) -> None:
    """Stores reject bad dimensions/counts, return [] when empty, and clamp top_k > N."""
    store = store_cls(dimension=4)

    # Empty store search returns []
    assert store.search(np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32), top_k=5) == []

    # Dimension mismatch on add & search
    with pytest.raises(ValueError):
        store.add(["bad"], np.ones((1, 3), dtype=np.float32))
    with pytest.raises(ValueError):
        store.add(["a", "b"], np.ones((1, 4), dtype=np.float32))
    with pytest.raises(ValueError):
        store.search(np.ones((3,), dtype=np.float32), top_k=2)

    store.add(["one", "two"], np.array([[1, 0, 0, 0], [0, 1, 0, 0]], dtype=np.float32))
    results = store.search(np.array([1, 0, 0, 0], dtype=np.float32), top_k=10)
    assert len(results) == 2


def test_faiss_save_and_load_persistence(tmp_path: Path) -> None:
    """FaissVectorStore save() -> load() restores exact vectors, IDs, and scores."""
    rng = np.random.default_rng(7)
    dim = 16
    ids = [f"doc_0_chunk_{i}" for i in range(6)]
    vectors = rng.normal(size=(6, dim)).astype(np.float32)
    query = rng.normal(size=(dim,)).astype(np.float32)

    original = FaissVectorStore(dimension=dim)
    original.add(ids, vectors)
    expected = original.search(query, top_k=4)

    save_dir = tmp_path / "faiss_index"
    original.save(save_dir)

    restored = FaissVectorStore.load(save_dir)
    assert restored.dimension == dim
    assert restored.count() == 6

    actual = restored.search(query, top_k=4)
    assert [r.chunk_id for r in actual] == [r.chunk_id for r in expected]
    for r_act, r_exp in zip(actual, expected):
        assert np.isclose(r_act.score, r_exp.score, atol=1e-6)
