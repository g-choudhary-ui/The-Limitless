import logging
from pathlib import Path
import uuid

from sqlalchemy.orm import Session

from app.core.config import BACKEND_DIR
from app.core.exceptions import (
    InvalidSubmissionError,
    LLMServiceError,
    ResourceNotFoundError,
)
from app.llm.base import StructuredLLMClient
from app.llm.prompts import RetrievedChunkContext, build_rag_grounded_prompt
from app.models.rag import DocumentChunk, StudyMaterial
from app.rag.chunker import chunk_pages
from app.rag.embeddings import EmbeddingProvider
from app.rag.ingestion import extract_pages_from_pdf_bytes, extract_pages_from_text
from app.rag.vector_store import FaissVectorStore, SearchResult
from app.repositories import learning_repo, rag_repo
from app.schemas.ai import AIMetadataOut
from app.schemas.rag import RagAnswerAIOut, RagAskAPIOut, RagCitationOut

logger = logging.getLogger(__name__)

DEFAULT_FAISS_BASE_DIR = BACKEND_DIR / "data" / "faiss_indexes"


class UserVectorIndexManager:
    """Manages per-user FaissVectorStore instances with disk persistence and in-memory caching."""

    def __init__(self, base_dir: str | Path = DEFAULT_FAISS_BASE_DIR) -> None:
        self.base_dir = Path(base_dir)
        self._cache: dict[uuid.UUID, FaissVectorStore] = {}

    def user_dir(self, user_id: uuid.UUID) -> Path:
        return self.base_dir / str(user_id)

    def get_or_create_store(self, user_id: uuid.UUID, dimension: int) -> FaissVectorStore:
        cached = self._cache.get(user_id)
        if cached is not None:
            return cached

        target_dir = self.user_dir(user_id)
        if (target_dir / "index.faiss").exists() and (target_dir / "meta.json").exists():
            store = FaissVectorStore.load(target_dir)
        else:
            store = FaissVectorStore(dimension=dimension)

        self._cache[user_id] = store
        return store

    def save_store(self, user_id: uuid.UUID, store: FaissVectorStore) -> None:
        store.save(self.user_dir(user_id))
        self._cache[user_id] = store


def _make_excerpt(content: str, max_chars: int = 220) -> str:
    collapsed = " ".join(content.split())
    if len(collapsed) <= max_chars:
        return collapsed
    return collapsed[: max_chars - 3].rstrip() + "..."


def ingest_material(
    db: Session,
    user_id: uuid.UUID,
    *,
    filename: str,
    content_type: str,
    raw_bytes_or_text: bytes | str,
    embedder: EmbeddingProvider,
    vector_manager: UserVectorIndexManager,
    skill_id: str | None = None,
    chunk_size: int = 800,
    chunk_overlap: int = 120,
) -> StudyMaterial:
    """Extract, chunk, store in PostgreSQL, embed, and persist per-user FAISS vectors."""
    cleaned_name = filename.strip()
    if not cleaned_name:
        raise InvalidSubmissionError("Filename cannot be empty.")

    if skill_id is not None and learning_repo.get_skill(db, skill_id) is None:
        raise ResourceNotFoundError(f"Skill '{skill_id}' not found.")

    is_pdf = content_type == "application/pdf" or cleaned_name.lower().endswith(".pdf")
    if is_pdf:
        if not isinstance(raw_bytes_or_text, bytes):
            raise InvalidSubmissionError("PDF uploads must be provided as raw bytes.")
        pages = extract_pages_from_pdf_bytes(raw_bytes_or_text, filename=cleaned_name)
    else:
        text_content = (
            raw_bytes_or_text.decode("utf-8", errors="replace")
            if isinstance(raw_bytes_or_text, bytes)
            else raw_bytes_or_text
        )
        pages = extract_pages_from_text(text_content, filename=cleaned_name)

    chunks = chunk_pages(
        pages,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        source_name=cleaned_name,
    )
    if not chunks:
        raise InvalidSubmissionError(f"No chunks produced for '{cleaned_name}'.")

    material = StudyMaterial(
        user_id=user_id,
        skill_id=skill_id,
        filename=cleaned_name,
        content_type=content_type,
        chunk_count=len(chunks),
    )
    rag_repo.create_material(db, material)

    chunk_orms = [
        DocumentChunk(
            id=uuid.uuid4(),
            material_id=material.id,
            user_id=user_id,
            chunk_index=c.chunk_index,
            page_number=c.page_number,
            char_count=c.char_count,
            has_code=c.has_code,
            content=c.content,
        )
        for c in chunks
    ]
    rag_repo.create_chunks(db, chunk_orms)

    vectors = embedder.embed_texts([c.content for c in chunks])
    store = vector_manager.get_or_create_store(user_id, embedder.dimension)
    store.add([str(c.id) for c in chunk_orms], vectors)
    vector_manager.save_store(user_id, store)

    db.commit()
    db.refresh(material)
    return material


def ask_question(
    db: Session,
    user_id: uuid.UUID,
    *,
    question: str,
    embedder: EmbeddingProvider,
    vector_manager: UserVectorIndexManager,
    llm_client: StructuredLLMClient | None,
    top_k: int = 4,
    min_score: float = 0.25,
    material_id: uuid.UUID | None = None,
) -> RagAskAPIOut:
    """Retrieve user-scoped relevant chunks and synthesize a grounded, cited answer."""
    cleaned_question = question.strip()
    if not cleaned_question:
        raise InvalidSubmissionError("Question cannot be empty.")

    allowed_chunk_ids: set[str] | None = None
    if material_id is not None:
        if rag_repo.get_material_for_user(db, user_id, material_id) is None:
            raise ResourceNotFoundError(f"Study material '{material_id}' not found.")
        allowed_chunk_ids = set(
            rag_repo.list_chunk_ids_for_material(db, user_id, material_id)
        )

    store = vector_manager.get_or_create_store(user_id, embedder.dimension)
    if store.count() == 0 or (allowed_chunk_ids is not None and not allowed_chunk_ids):
        return RagAskAPIOut(
            answer="I could not find relevant information in your uploaded study materials.",
            found_in_context=False,
            confidence="insufficient_context",
            citations=[],
            meta=AIMetadataOut(
                mode="deterministic_fallback",
                model="retrieval-gate",
                latency_ms=0,
                total_tokens=None,
            ),
        )

    query_vec = embedder.embed_query(cleaned_question)
    # Search entire per-user store when filtering by material_id so large unrelated PDFs
    # cannot crowd out smaller target PDFs before post-filtering.
    search_k = store.count() if allowed_chunk_ids is not None else min(top_k, store.count())
    raw_hits: list[SearchResult] = store.search(query_vec, top_k=search_k)

    filtered_hits = [
        hit
        for hit in raw_hits
        if hit.score >= min_score
        and (allowed_chunk_ids is None or hit.chunk_id in allowed_chunk_ids)
    ][:top_k]

    if not filtered_hits:
        return RagAskAPIOut(
            answer=(
                "Your uploaded study materials do not appear to cover this question "
                "(no passages met the minimum relevance threshold)."
            ),
            found_in_context=False,
            confidence="insufficient_context",
            citations=[],
            meta=AIMetadataOut(
                mode="deterministic_fallback",
                model="retrieval-gate",
                latency_ms=0,
                total_tokens=None,
            ),
        )

    chunk_uuids = [uuid.UUID(hit.chunk_id) for hit in filtered_hits]
    db_rows = rag_repo.get_chunks_by_ids(db, user_id, chunk_uuids)
    row_map: dict[str, tuple[DocumentChunk, StudyMaterial]] = {
        str(chunk.id): (chunk, material) for chunk, material in db_rows
    }

    retrieved_contexts: list[RetrievedChunkContext] = []
    score_map: dict[str, float] = {}
    ordered_chunks: list[tuple[DocumentChunk, StudyMaterial, float]] = []

    for hit in filtered_hits:
        pair = row_map.get(hit.chunk_id)
        if pair is None:
            continue
        chunk_orm, material_orm = pair
        score_map[hit.chunk_id] = hit.score
        ordered_chunks.append((chunk_orm, material_orm, hit.score))
        retrieved_contexts.append(
            RetrievedChunkContext(
                chunk_id=hit.chunk_id,
                filename=material_orm.filename,
                page_number=chunk_orm.page_number,
                score=hit.score,
                content=chunk_orm.content,
            )
        )

    if not retrieved_contexts:
        return RagAskAPIOut(
            answer="No matching study material chunks were found for your account.",
            found_in_context=False,
            confidence="insufficient_context",
            citations=[],
            meta=AIMetadataOut(
                mode="deterministic_fallback",
                model="retrieval-gate",
                latency_ms=0,
                total_tokens=None,
            ),
        )

    if llm_client is not None:
        spec = build_rag_grounded_prompt(
            question=cleaned_question,
            retrieved_chunks=retrieved_contexts,
        )
        try:
            ai_res = llm_client.generate_structured(
                prompt=spec.prompt,
                response_model=RagAnswerAIOut,
                system_instruction=spec.system_instruction,
                temperature=0.1,
                max_output_tokens=1024,
            )
            valid_cited_ids: list[str] = []
            seen: set[str] = set()
            for cid in ai_res.data.cited_chunk_ids:
                if cid in row_map and cid not in seen:
                    valid_cited_ids.append(cid)
                    seen.add(cid)

            citations: list[RagCitationOut] = []
            if ai_res.data.found_in_context:
                for cid in valid_cited_ids:
                    chunk_orm, material_orm = row_map[cid]
                    citations.append(
                        RagCitationOut(
                            chunk_id=cid,
                            material_id=material_orm.id,
                            filename=material_orm.filename,
                            page_number=chunk_orm.page_number,
                            score=round(score_map[cid], 4),
                            excerpt=_make_excerpt(chunk_orm.content),
                        )
                    )

            return RagAskAPIOut(
                answer=ai_res.data.answer,
                found_in_context=ai_res.data.found_in_context,
                confidence=ai_res.data.confidence,
                citations=citations,
                meta=AIMetadataOut(
                    mode="live_gemini",
                    model=ai_res.model,
                    latency_ms=ai_res.latency_ms,
                    total_tokens=ai_res.total_tokens,
                ),
            )
        except LLMServiceError as exc:
            logger.warning("RAG ask_question falling back due to LLM error: %s", exc)

    # Honest grounded deterministic fallback returning relevant source snippets & citations
    top_chunk, top_mat, top_score = ordered_chunks[0]
    fallback_citations = [
        RagCitationOut(
            chunk_id=str(chunk_orm.id),
            material_id=mat_orm.id,
            filename=mat_orm.filename,
            page_number=chunk_orm.page_number,
            score=round(score, 4),
            excerpt=_make_excerpt(chunk_orm.content),
        )
        for chunk_orm, mat_orm, score in ordered_chunks
    ]
    return RagAskAPIOut(
        answer=(
            f"From your notes ({top_mat.filename}, p.{top_chunk.page_number}): "
            f"{_make_excerpt(top_chunk.content, max_chars=320)}"
        ),
        found_in_context=True,
        confidence="medium" if top_score >= 0.45 else "low",
        citations=fallback_citations,
        meta=AIMetadataOut(
            mode="deterministic_fallback",
            model="deterministic-fallback",
            latency_ms=0,
            total_tokens=None,
        ),
    )


class RagPipelineService:
    """Convenience facade bundling embedder, vector manager, and optional LLM client."""

    def __init__(
        self,
        *,
        embedder: EmbeddingProvider,
        vector_manager: UserVectorIndexManager,
        llm_client: StructuredLLMClient | None = None,
    ) -> None:
        self.embedder = embedder
        self.vector_manager = vector_manager
        self.llm_client = llm_client

    def ingest_material(
        self,
        db: Session,
        user_id: uuid.UUID,
        *,
        filename: str,
        content_type: str,
        raw_bytes_or_text: bytes | str,
        skill_id: str | None = None,
    ) -> StudyMaterial:
        return ingest_material(
            db,
            user_id,
            filename=filename,
            content_type=content_type,
            raw_bytes_or_text=raw_bytes_or_text,
            embedder=self.embedder,
            vector_manager=self.vector_manager,
            skill_id=skill_id,
        )

    def ask_question(
        self,
        db: Session,
        user_id: uuid.UUID,
        *,
        question: str,
        top_k: int = 4,
        min_score: float = 0.25,
        material_id: uuid.UUID | None = None,
    ) -> RagAskAPIOut:
        return ask_question(
            db,
            user_id,
            question=question,
            embedder=self.embedder,
            vector_manager=self.vector_manager,
            llm_client=self.llm_client,
            top_k=top_k,
            min_score=min_score,
            material_id=material_id,
        )
