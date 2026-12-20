"""Side-by-side NumpyVectorStore vs. FaissVectorStore retrieval playground using all-MiniLM-L6-v2."""

from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.rag.chunker import chunk_pages
from app.rag.embeddings import SentenceTransformerEmbedder
from app.rag.ingestion import extract_pages_from_text
from app.rag.vector_store import FaissVectorStore, NumpyVectorStore
from scripts.playground_chunker import SAMPLE_CS_NOTES


def main() -> None:
    pages = extract_pages_from_text(SAMPLE_CS_NOTES, filename="bst_notes.md")
    chunks = chunk_pages(
        pages,
        chunk_size=400,
        chunk_overlap=80,
        source_name="bst_notes.md",
    )

    chunk_ids = [f"chunk_{c.chunk_index}" for c in chunks]
    chunk_texts = [c.content for c in chunks]
    chunk_map = dict(zip(chunk_ids, chunks))

    print("Loading SentenceTransformer('all-MiniLM-L6-v2')...")
    embedder = SentenceTransformerEmbedder(model_name="all-MiniLM-L6-v2")
    vectors = embedder.embed_texts(chunk_texts)
    print(f"Embedded {len(chunks)} chunks -> shape={vectors.shape}, dtype={vectors.dtype}\n")

    np_store = NumpyVectorStore(dimension=embedder.dimension)
    faiss_store = FaissVectorStore(dimension=embedder.dimension)
    np_store.add(chunk_ids, vectors)
    faiss_store.add(chunk_ids, vectors)

    queries = [
        "Why did Node 25 break the left subtree rule?",
        "What is the time complexity?",
    ]

    for query in queries:
        print(f"=== Query: {query!r} ===")
        q_vec = embedder.embed_query(query)
        np_results = np_store.search(q_vec, top_k=3)
        faiss_results = faiss_store.search(q_vec, top_k=3)

        for np_res, faiss_res in zip(np_results, faiss_results):
            diff = abs(np_res.score - faiss_res.score)
            preview = chunk_map[np_res.chunk_id].content.replace("\n", " ")[:95]
            print(
                f"  Rank {np_res.rank} | NP: {np_res.chunk_id} ({np_res.score:.6f}) "
                f"| FAISS: {faiss_res.chunk_id} ({faiss_res.score:.6f}) | diff={diff:.2e}"
            )
            print(f"         Preview: {preview}...")
        print()


if __name__ == "__main__":
    main()
