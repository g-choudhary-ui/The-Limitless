from collections.abc import Generator
from pathlib import Path
import re
from typing import Any, TypeVar
import uuid

from fastapi.testclient import TestClient
import numpy as np
from pydantic import BaseModel
import pymupdf
import pytest
from sqlalchemy.orm import Session

from app.api.deps import (
    get_optional_llm_client,
    get_rag_embedder,
    get_vector_manager,
)
from app.db.seed import seed_curriculum
from app.db.session import engine, get_db
from app.llm.base import StructuredGenerationResult
from app.main import create_app
from app.rag.embeddings import l2_normalize
from app.rag.evaluation import (
    EvalQuery,
    compute_hit_rate_at_k,
    compute_mrr,
    evaluate_retriever,
)
from app.rag.pipeline import UserVectorIndexManager
from app.schemas.rag import RagAnswerAIOut

T = TypeVar("T", bound=BaseModel)


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
    """Isolate each E2E RAG test inside a rolled-back PostgreSQL transaction."""
    connection = engine.connect()
    outer_transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        seed_curriculum(session)
        yield session
    finally:
        session.close()
        outer_transaction.rollback()
        connection.close()


class SyntheticRagEmbedder:
    """Fast deterministic 4D unit embedder for offline HTTP E2E tests."""

    _axes: tuple[tuple[str, ...], ...] = (
        ("quantum", "cache", "protocol", "coherence"),
        ("bst", "tree", "invariant", "ancestor", "bounds"),
        ("recursion", "base", "case", "stack"),
        ("cooking", "pasta", "recipe", "tomato"),
    )

    @property
    def dimension(self) -> int:
        return len(self._axes)

    def _encode_one(self, text: str) -> np.ndarray:
        tokens = set(re.findall(r"[a-z0-9]+", text.lower()))
        vec = np.zeros((self.dimension,), dtype=np.float32)
        for idx, keywords in enumerate(self._axes):
            vec[idx] = float(sum(1 for kw in keywords if kw in tokens))
        return l2_normalize(vec)

    def embed_texts(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.empty((0, self.dimension), dtype=np.float32)
        return np.vstack([self._encode_one(t) for t in texts]).astype(np.float32)

    def embed_query(self, text: str) -> np.ndarray:
        return self._encode_one(text)


class MockRagLLMClient:
    def generate_structured(
        self,
        *,
        prompt: str,
        response_model: type[T],
        system_instruction: str | None = None,
        temperature: float = 0.2,
        max_output_tokens: int = 1024,
    ) -> StructuredGenerationResult[T]:
        chunk_ids = re.findall(r"\[chunk_id=([^\]]+)\]", prompt)
        answer = RagAnswerAIOut(
            answer="The Quantum Cache Protocol maintains coherence across distributed cache nodes.",
            found_in_context=True,
            cited_chunk_ids=chunk_ids[:1],
            confidence="high",
        )
        return StructuredGenerationResult(
            data=answer,  # type: ignore[arg-type]
            model="gemini-3.5-flash-lite",
            latency_ms=88,
            total_tokens=164,
        )


def _register_and_login(client: TestClient, name: str) -> dict[str, str]:
    email = f"{name.lower().replace(' ', '.')}.{uuid.uuid4().hex[:8]}@limitless.test"
    password = "StrongStudentPass123!"
    assert (
        client.post(
            "/api/v1/auth/register",
            json={"email": email, "password": password, "full_name": name},
        ).status_code
        == 201
    )
    login = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _make_pdf_bytes(text: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    raw = doc.tobytes()
    doc.close()
    return raw


def test_evaluation_metrics_math() -> None:
    """Hit@1, Hit@3, and MRR match exact theoretical values for [1, 3, None]."""
    ranks = [1, 3, None]
    assert np.isclose(compute_hit_rate_at_k(ranks, 1), 1 / 3)
    assert np.isclose(compute_hit_rate_at_k(ranks, 3), 2 / 3)
    assert np.isclose(compute_mrr(ranks, k=3), (1.0 + 1 / 3 + 0.0) / 3)

    corpus = {
        "q1": ["BST invariant enforces ancestor bounds.", "Unrelated", "Other"],
        "q2": ["Other", "Unrelated", "Recursion needs a reachable base case."],
        "q3": ["Nothing matches here.", "Still nothing.", "Nope."],
    }
    queries = [
        EvalQuery(query="q1", expected_substring="ancestor bounds"),
        EvalQuery(query="q2", expected_substring="reachable base case"),
        EvalQuery(query="q3", expected_substring="dynamic programming"),
    ]
    report = evaluate_retriever(queries, lambda q, k: corpus[q][:k], k=3)
    assert report.total_queries == 3
    assert np.isclose(report.hit_rate_at_1, 1 / 3)
    assert np.isclose(report.hit_rate_at_k, 2 / 3)
    assert np.isclose(report.mrr, (1.0 + 1 / 3) / 3)


def test_rag_upload_pdf_and_markdown_and_list(
    db_session: Session,
    tmp_path: Path,
) -> None:
    """Multipart PDF & Markdown uploads return 201 and list under current_user's materials."""
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_rag_embedder] = lambda: SyntheticRagEmbedder()
    app.dependency_overrides[get_vector_manager] = lambda: UserVectorIndexManager(tmp_path)
    app.dependency_overrides[get_optional_llm_client] = lambda: MockRagLLMClient()
    client = TestClient(app)

    headers = _register_and_login(client, "Uploader")
    pdf_bytes = _make_pdf_bytes("BST invariant keeps left subtree nodes below ancestor bounds.")

    up_pdf = client.post(
        "/api/v1/rag/materials/upload",
        headers=headers,
        data={"skill_id": "bst_invariants"},
        files={"file": ("bst_notes.pdf", pdf_bytes, "application/pdf")},
    )
    assert up_pdf.status_code == 201
    pdf_data = up_pdf.json()
    assert pdf_data["filename"] == "bst_notes.pdf"
    assert pdf_data["content_type"] == "application/pdf"
    assert pdf_data["skill_id"] == "bst_invariants"
    assert pdf_data["chunk_count"] >= 1

    up_md = client.post(
        "/api/v1/rag/materials/upload",
        headers=headers,
        files={"file": ("recursion.md", b"# Recursion\nAlways define a base case.", "text/markdown")},
    )
    assert up_md.status_code == 201

    mats = client.get("/api/v1/rag/materials", headers=headers)
    assert mats.status_code == 200
    filenames = {m["filename"] for m in mats.json()}
    assert filenames == {"bst_notes.pdf", "recursion.md"}


def test_rag_upload_guardrails_and_auth(
    db_session: Session,
    tmp_path: Path,
) -> None:
    """Rejects unauthenticated calls (401), bad extensions (400), empty files (400), and >10MB (413)."""
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_rag_embedder] = lambda: SyntheticRagEmbedder()
    app.dependency_overrides[get_vector_manager] = lambda: UserVectorIndexManager(tmp_path)
    app.dependency_overrides[get_optional_llm_client] = lambda: MockRagLLMClient()
    client = TestClient(app)

    assert client.get("/api/v1/rag/materials").status_code == 401
    assert client.post("/api/v1/rag/ask", json={"question": "What is BST?"}).status_code == 401
    assert (
        client.post(
            "/api/v1/rag/materials/upload",
            files={"file": ("notes.txt", b"hello", "text/plain")},
        ).status_code
        == 401
    )

    headers = _register_and_login(client, "Guard Tester")

    bad_ext = client.post(
        "/api/v1/rag/materials/upload",
        headers=headers,
        files={"file": ("diagram.png", b"PNGDATA", "image/png")},
    )
    assert bad_ext.status_code == 400

    bad_exe = client.post(
        "/api/v1/rag/materials/upload",
        headers=headers,
        files={"file": ("virus.exe", b"MZ", "application/octet-stream")},
    )
    assert bad_exe.status_code == 400

    empty_file = client.post(
        "/api/v1/rag/materials/upload",
        headers=headers,
        files={"file": ("empty.txt", b"", "text/plain")},
    )
    assert empty_file.status_code == 400

    too_big = client.post(
        "/api/v1/rag/materials/upload",
        headers=headers,
        files={"file": ("huge.txt", b"x" * (10 * 1024 * 1024 + 1), "text/plain")},
    )
    assert too_big.status_code == 413


def test_rag_ask_cited_qa_and_cross_user_isolation(
    db_session: Session,
    tmp_path: Path,
) -> None:
    """Student A gets grounded cited answer; Student B cannot list, retrieve, or filter A's notes."""
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_rag_embedder] = lambda: SyntheticRagEmbedder()
    app.dependency_overrides[get_vector_manager] = lambda: UserVectorIndexManager(tmp_path)
    app.dependency_overrides[get_optional_llm_client] = lambda: MockRagLLMClient()
    client = TestClient(app)

    headers_a = _register_and_login(client, "Student A")
    headers_b = _register_and_login(client, "Student B")

    upload_a = client.post(
        "/api/v1/rag/materials/upload",
        headers=headers_a,
        files={
            "file": (
                "quantum_notes.md",
                b"The Quantum Cache Protocol preserves coherence across distributed cache nodes.",
                "text/markdown",
            )
        },
    )
    assert upload_a.status_code == 201
    mat_a_id = upload_a.json()["id"]

    # Student A asks -> grounded answer + citation
    ask_a = client.post(
        "/api/v1/rag/ask",
        headers=headers_a,
        json={"question": "How does Quantum Cache Protocol work?", "top_k": 4, "min_score": 0.25},
    )
    assert ask_a.status_code == 200
    body_a = ask_a.json()
    assert body_a["found_in_context"] is True
    assert body_a["meta"]["mode"] == "live_gemini"
    assert len(body_a["citations"]) == 1
    assert body_a["citations"][0]["material_id"] == mat_a_id
    assert body_a["citations"][0]["filename"] == "quantum_notes.md"

    # Student B sees empty materials list
    mats_b = client.get("/api/v1/rag/materials", headers=headers_b)
    assert mats_b.status_code == 200
    assert mats_b.json() == []

    # Student B asks about Student A's notes -> found_in_context=False
    ask_b = client.post(
        "/api/v1/rag/ask",
        headers=headers_b,
        json={"question": "How does Quantum Cache Protocol work?"},
    )
    assert ask_b.status_code == 200
    assert ask_b.json()["found_in_context"] is False
    assert ask_b.json()["citations"] == []

    # Student B tries filtering by Student A's material_id -> 404
    ask_b_filtered = client.post(
        "/api/v1/rag/ask",
        headers=headers_b,
        json={"question": "Quantum Cache Protocol", "material_id": mat_a_id},
    )
    assert ask_b_filtered.status_code == 404
