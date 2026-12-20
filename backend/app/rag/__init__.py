from app.rag.chunker import chunk_pages, chunk_text
from app.rag.embeddings import EmbeddingProvider, SentenceTransformerEmbedder, l2_normalize
from app.rag.evaluation import (
    EvalQuery,
    QueryEvalDetail,
    RetrievalEvalReport,
    compute_hit_rate_at_k,
    compute_mrr,
    evaluate_retriever,
    find_first_matching_rank,
)
from app.rag.ingestion import (
    clean_extracted_text,
    extract_pages_from_pdf_bytes,
    extract_pages_from_text,
)
from app.rag.pipeline import (
    RagPipelineService,
    UserVectorIndexManager,
    ask_question,
    ingest_material,
)
from app.rag.schemas import PageText, TextChunk
from app.rag.vector_store import FaissVectorStore, NumpyVectorStore, SearchResult, VectorStore

__all__ = [
    "PageText",
    "TextChunk",
    "clean_extracted_text",
    "extract_pages_from_pdf_bytes",
    "extract_pages_from_text",
    "chunk_text",
    "chunk_pages",
    "EmbeddingProvider",
    "SentenceTransformerEmbedder",
    "l2_normalize",
    "SearchResult",
    "VectorStore",
    "NumpyVectorStore",
    "FaissVectorStore",
    "UserVectorIndexManager",
    "RagPipelineService",
    "ingest_material",
    "ask_question",
    "EvalQuery",
    "QueryEvalDetail",
    "RetrievalEvalReport",
    "compute_hit_rate_at_k",
    "compute_mrr",
    "evaluate_retriever",
    "find_first_matching_rank",
]
