"""Empirical retrieval evaluation benchmark comparing chunk sizes via Hit@1, Hit@3, and MRR."""

from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.rag.chunker import chunk_pages
from app.rag.embeddings import SentenceTransformerEmbedder
from app.rag.evaluation import EvalQuery, evaluate_retriever
from app.rag.ingestion import extract_pages_from_text
from app.rag.vector_store import FaissVectorStore

STUDY_CORPUS = """# Algorithms & Systems Study Notes

## 1. Binary Search Trees & Global Bounds
A Binary Search Tree cannot be validated solely by checking immediate parent-child values.
Every node in the left subtree must stay strictly smaller than every ancestor where the path turned left.
For instance, if root is 20, left child is 10, and right child of 10 is 25, then 25 violates the global upper bound of 20.
To validate correctly, pass explicit (low, high) interval bounds down recursive calls in O(n) time and O(h) stack space.

## 2. Recursion & Terminating Base Cases
Every recursive function requires a reachable base case that stops self-calls before exhausting the call stack.
For example, if `countdown(n)` only checks `if n == 1: return 1` and recurses with `countdown(n - 1)`, calling `countdown(0)` skips the base case and triggers infinite recursion (`RecursionError`).
Using defensive inequality bounds such as `if n <= 1` prevents negative overshoot bugs.

## 3. Dynamic Programming & Memoization
Naive recursive Fibonacci recomputes overlapping subproblems exponentially in O(2^n) time.
Memoization stores each solved subproblem result in a dictionary keyed by state `n`, turning repeated subtree evaluations into O(1) cache lookups and dropping overall time complexity to O(n).

## 4. Cache-Aside & Stale Read Invalidation
In a cache-aside architecture, reads check Redis first and fall back to PostgreSQL on a cache miss before populating the cache.
If an application writes an updated record to PostgreSQL without invalidating or deleting the old cache key, subsequent reads suffer stale data inconsistency until the TTL expires.
"""

GOLD_QUERIES = [
    EvalQuery(
        query="Why does node 25 under 10 break a BST rooted at 20?",
        expected_substring="global upper bound of 20",
    ),
    EvalQuery(
        query="What happens when countdown(0) skips the n == 1 base case?",
        expected_substring="infinite recursion",
    ),
    EvalQuery(
        query="How does memoization reduce Fibonacci from exponential to linear time?",
        expected_substring="O(1) cache lookups",
    ),
    EvalQuery(
        query="What risk happens when database writes forget to invalidate Redis?",
        expected_substring="stale data inconsistency",
    ),
    EvalQuery(
        query="What is the space complexity of recursive BST range validation?",
        expected_substring="O(h) stack space",
    ),
    EvalQuery(
        query="How can recursion prevent negative overshoot below base case 1?",
        expected_substring="if n <= 1",
    ),
]


def run_benchmark(chunk_size: int, chunk_overlap: int, embedder: SentenceTransformerEmbedder) -> None:
    pages = extract_pages_from_text(STUDY_CORPUS, filename="cs_notes.md")
    chunks = chunk_pages(
        pages,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        source_name="cs_notes.md",
    )

    chunk_ids = [f"c_{c.chunk_index}" for c in chunks]
    chunk_lookup = {f"c_{c.chunk_index}": c.content for c in chunks}
    vectors = embedder.embed_texts([c.content for c in chunks])

    store = FaissVectorStore(dimension=embedder.dimension)
    store.add(chunk_ids, vectors)

    def retrieve(query: str, k: int) -> list[str]:
        q_vec = embedder.embed_query(query)
        hits = store.search(q_vec, top_k=k)
        return [chunk_lookup[h.chunk_id] for h in hits]

    report = evaluate_retriever(GOLD_QUERIES, retrieve, k=3)
    print(f"=== Config: chunk_size={chunk_size}, overlap={chunk_overlap} (chunks={len(chunks)}) ===")
    print(
        f"Hit@1={report.hit_rate_at_1:.3f} | Hit@3={report.hit_rate_at_k:.3f} | MRR={report.mrr:.3f}"
    )
    for d in report.details:
        print(f"  rank={str(d.found_rank):>4} | rr={d.reciprocal_rank:.2f} | {d.query}")
    print()


def main() -> None:
    print("Loading SentenceTransformer('all-MiniLM-L6-v2') once...")
    embedder = SentenceTransformerEmbedder(model_name="all-MiniLM-L6-v2")
    run_benchmark(chunk_size=220, chunk_overlap=40, embedder=embedder)
    run_benchmark(chunk_size=500, chunk_overlap=80, embedder=embedder)


if __name__ == "__main__":
    main()
