from collections.abc import Generator
from pathlib import Path
import re
from typing import Any, TypeVar
import uuid

import numpy as np
from pydantic import BaseModel
import pymupdf
import pytest
from sqlalchemy.orm import Session

from app.core.exceptions import LLMServiceError, ResourceNotFoundError
from app.db.seed import seed_curriculum
from app.db.session import engine
from app.llm.base import StructuredGenerationResult
from app.models import DocumentChunk, StudyMaterial, User
from app.rag.embeddings import l2_normalize
from app.rag.pipeline import UserVectorIndexManager, ask_question, ingest_material
from app.schemas.rag import RagAnswerAIOut

T = TypeVar("T", bound=BaseModel)


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
    """Isolate each RAG pipeline test inside a rolled-back PostgreSQL transaction."""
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


class SyntheticKeywordEmbedder:
    """Deterministic 4D unit-vector embedder mapping distinct topic vocabularies cleanly."""

    _axes: tuple[tuple[str, ...], ...] = (
        ("quantum", "cache", "protocol", "coherence"),
        ("bst", "tree", "invariant", "ancestor", "left", "right"),
        ("operating", "paging", "virtual", "memory", "kernel"),
        ("pasta", "recipe", "cooking", "tomato"),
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


class FakeRagLLMClient:
    """Test double that can echo real chunk_ids plus an injected hallucinated ID."""

    def __init__(self, *, inject_hallucinated_id: bool = False) -> None:
        self.inject_hallucinated_id = inject_hallucinated_id
        self.calls: list[dict[str, Any]] = []

    def generate_structured(
        self,
        *,
        prompt: str,
        response_model: type[T],
        system_instruction: str | None = None,
        temperature: float = 0.2,
        max_output_tokens: int = 1024,
    ) -> StructuredGenerationResult[T]:
        self.calls.append(
            {
                "prompt": prompt,
                "response_model": response_model,
                "system_instruction": system_instruction,
                "temperature": temperature,
            }
        )
        found_ids = re.findall(r"\[chunk_id=([^\]]+)\]", prompt)
        cited = found_ids[:1]
        if self.inject_hallucinated_id:
            cited.append("fake-uuid-999")

        answer = RagAnswerAIOut(
            answer="Grounded answer synthesized from your uploaded study notes.",
            found_in_context=True,
            cited_chunk_ids=cited,
            confidence="high",
        )
        return StructuredGenerationResult(
            data=answer,  # type: ignore[arg-type]
            model="fake-gemini-rag",
            latency_ms=55,
            total_tokens=180,
        )


class Failing429LLMClient:
    def generate_structured(self, **_kwargs: Any) -> Any:
        raise LLMServiceError("429 RESOURCE_EXHAUSTED")


def _create_user(db: Session, tag: str) -> User:
    user = User(
        email=f"rag.{tag}.{uuid.uuid4().hex[:8]}@limitless.test",
        hashed_password="hashed_password",
        full_name=f"RAG User {tag}",
    )
    db.add(user)
    db.flush()
    return user


def test_ingest_persists_postgres_and_disk_faiss_index(
    db_session: Session,
    tmp_path: Path,
) -> None:
    """Ingesting a PDF saves StudyMaterial + DocumentChunk rows and reloads FAISS from disk."""
    user = _create_user(db_session, "ingest")
    embedder = SyntheticKeywordEmbedder()
    manager = UserVectorIndexManager(base_dir=tmp_path)

    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_text((72, 72), "BST invariant ensures every left descendant stays below ancestor bounds.")
    pdf_bytes = pdf.tobytes()
    pdf.close()

    material = ingest_material(
        db_session,
        user.id,
        filename="bst_guide.pdf",
        content_type="application/pdf",
        raw_bytes_or_text=pdf_bytes,
        embedder=embedder,
        vector_manager=manager,
        skill_id="bst_invariants",
    )

    assert material.filename == "bst_guide.pdf"
    assert material.chunk_count == 1
    assert db_session.query(StudyMaterial).filter(StudyMaterial.user_id == user.id).count() == 1
    assert db_session.query(DocumentChunk).filter(DocumentChunk.material_id == material.id).count() == 1

    user_index_dir = tmp_path / str(user.id)
    assert (user_index_dir / "index.faiss").exists()
    assert (user_index_dir / "meta.json").exists()

    # Fresh manager (empty in-memory cache) reloads from disk cleanly
    fresh_manager = UserVectorIndexManager(base_dir=tmp_path)
    llm = FakeRagLLMClient()
    res = ask_question(
        db_session,
        user.id,
        question="Explain the BST left ancestor invariant",
        embedder=embedder,
        vector_manager=fresh_manager,
        llm_client=llm,
    )
    assert res.found_in_context is True
    assert res.meta.mode == "live_gemini"
    assert len(res.citations) == 1
    assert res.citations[0].filename == "bst_guide.pdf"
    assert res.citations[0].page_number == 1


def test_multi_user_rag_isolation(db_session: Session, tmp_path: Path) -> None:
    """Student B cannot retrieve Student A's secret notes or filter by Student A's material_id."""
    user_a = _create_user(db_session, "alice")
    user_b = _create_user(db_session, "bob")
    embedder = SyntheticKeywordEmbedder()
    manager = UserVectorIndexManager(base_dir=tmp_path)
    llm = FakeRagLLMClient()

    mat_a = ingest_material(
        db_session,
        user_a.id,
        filename="quantum_secret.md",
        content_type="text/markdown",
        raw_bytes_or_text="The Quantum Cache Protocol synchronizes multi-core coherence lines.",
        embedder=embedder,
        vector_manager=manager,
    )

    res_b = ask_question(
        db_session,
        user_b.id,
        question="What is the Quantum Cache Protocol?",
        embedder=embedder,
        vector_manager=manager,
        llm_client=llm,
    )
    assert res_b.found_in_context is False
    assert res_b.citations == []
    assert len(llm.calls) == 0

    with pytest.raises(ResourceNotFoundError):
        ask_question(
            db_session,
            user_b.id,
            question="What is the Quantum Cache Protocol?",
            embedder=embedder,
            vector_manager=manager,
            llm_client=llm,
            material_id=mat_a.id,
        )


def test_min_score_similarity_gate_skips_llm(db_session: Session, tmp_path: Path) -> None:
    """Irrelevant query below min_score refuses cleanly with 0 LLM calls."""
    user = _create_user(db_session, "gate")
    embedder = SyntheticKeywordEmbedder()
    manager = UserVectorIndexManager(base_dir=tmp_path)
    llm = FakeRagLLMClient()

    ingest_material(
        db_session,
        user.id,
        filename="bst_notes.md",
        content_type="text/markdown",
        raw_bytes_or_text="BST invariant bounds must propagate from every ancestor.",
        embedder=embedder,
        vector_manager=manager,
    )

    res = ask_question(
        db_session,
        user.id,
        question="How do I cook a tomato pasta recipe?",
        embedder=embedder,
        vector_manager=manager,
        llm_client=llm,
        min_score=0.25,
    )
    assert res.found_in_context is False
    assert res.confidence == "insufficient_context"
    assert res.citations == []
    assert res.meta.latency_ms == 0
    assert len(llm.calls) == 0


def test_hallucinated_citation_stripped_and_429_fallback(
    db_session: Session,
    tmp_path: Path,
) -> None:
    """Fake citation IDs are stripped, and 429 outage falls back honestly with real citations."""
    user = _create_user(db_session, "cite")
    embedder = SyntheticKeywordEmbedder()
    manager = UserVectorIndexManager(base_dir=tmp_path)

    ingest_material(
        db_session,
        user.id,
        filename="quantum.md",
        content_type="text/markdown",
        raw_bytes_or_text="Quantum Cache Protocol ensures strict coherence across nodes.",
        embedder=embedder,
        vector_manager=manager,
    )

    llm_hallucinating = FakeRagLLMClient(inject_hallucinated_id=True)
    res = ask_question(
        db_session,
        user.id,
        question="Explain Quantum Cache Protocol coherence",
        embedder=embedder,
        vector_manager=manager,
        llm_client=llm_hallucinating,
    )
    assert res.found_in_context is True
    assert res.meta.mode == "live_gemini"
    cited_ids = [c.chunk_id for c in res.citations]
    assert "fake-uuid-999" not in cited_ids
    assert len(cited_ids) == 1
    assert llm_hallucinating.calls[0]["temperature"] == 0.1

    # 429 fallback still returns grounded snippet + real RagCitationOut
    res_fallback = ask_question(
        db_session,
        user.id,
        question="Explain Quantum Cache Protocol coherence",
        embedder=embedder,
        vector_manager=manager,
        llm_client=Failing429LLMClient(),
    )
    assert res_fallback.found_in_context is True
    assert res_fallback.meta.mode == "deterministic_fallback"
    assert len(res_fallback.citations) == 1
    assert res_fallback.citations[0].filename == "quantum.md"


def test_material_id_filter_avoids_post_filtering_trap(
    db_session: Session,
    tmp_path: Path,
) -> None:
    """Filtering by material_id finds target PDF chunks even when larger unrelated PDFs exist."""
    user = _create_user(db_session, "filter")
    embedder = SyntheticKeywordEmbedder()
    manager = UserVectorIndexManager(base_dir=tmp_path)
    llm = FakeRagLLMClient()

    # Large OS material with 5 chunks
    os_text = "\n\n".join(
        [f"Section {i}: Operating virtual memory paging kernel tables." for i in range(5)]
    )
    ingest_material(
        db_session,
        user.id,
        filename="os.md",
        content_type="text/markdown",
        raw_bytes_or_text=os_text,
        embedder=embedder,
        vector_manager=manager,
        chunk_size=80,
        chunk_overlap=10,
    )

    # Small BST material with 1 chunk
    mat_bst = ingest_material(
        db_session,
        user.id,
        filename="bst.md",
        content_type="text/markdown",
        raw_bytes_or_text="BST invariant checks left and right ancestor bounds.",
        embedder=embedder,
        vector_manager=manager,
    )

    # Query mixes OS + BST terms with top_k=1 filtered strictly to bst.md
    res = ask_question(
        db_session,
        user.id,
        question="Operating virtual memory paging vs BST invariant",
        embedder=embedder,
        vector_manager=manager,
        llm_client=llm,
        top_k=1,
        material_id=mat_bst.id,
    )
    assert res.found_in_context is True
    assert len(res.citations) == 1
    assert res.citations[0].material_id == mat_bst.id
    assert res.citations[0].filename == "bst.md"
