from collections.abc import Callable, Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class EvalQuery:
    query: str
    expected_substring: str
    case_sensitive: bool = False


@dataclass(frozen=True)
class QueryEvalDetail:
    query: str
    expected_substring: str
    found_rank: int | None
    hit_at_k: bool
    reciprocal_rank: float


@dataclass(frozen=True)
class RetrievalEvalReport:
    total_queries: int
    k: int
    hit_rate_at_1: float
    hit_rate_at_k: float
    mrr: float
    details: tuple[QueryEvalDetail, ...]


def compute_hit_rate_at_k(ranks: Sequence[int | None], k: int) -> float:
    """Return fraction of queries whose matching chunk appears within top-k."""
    if k <= 0:
        raise ValueError("k must be greater than 0.")
    if not ranks:
        return 0.0
    hits = sum(1 for r in ranks if r is not None and 1 <= r <= k)
    return hits / len(ranks)


def compute_mrr(ranks: Sequence[int | None], k: int | None = None) -> float:
    """Compute Mean Reciprocal Rank across queries (0 when absent or beyond k)."""
    if k is not None and k <= 0:
        raise ValueError("k must be greater than 0.")
    if not ranks:
        return 0.0

    total_rr = 0.0
    for r in ranks:
        if r is not None and r >= 1 and (k is None or r <= k):
            total_rr += 1.0 / r
    return total_rr / len(ranks)


def find_first_matching_rank(
    retrieved_contents: Sequence[str],
    expected_substring: str,
    *,
    case_sensitive: bool = False,
) -> int | None:
    """Return 1-indexed rank of the first retrieved passage containing expected_substring."""
    needle = expected_substring if case_sensitive else expected_substring.lower()
    for rank, content in enumerate(retrieved_contents, start=1):
        haystack = content if case_sensitive else content.lower()
        if needle in haystack:
            return rank
    return None


def evaluate_retriever(
    eval_queries: Sequence[EvalQuery],
    retrieve_fn: Callable[[str, int], Sequence[str]],
    *,
    k: int = 3,
) -> RetrievalEvalReport:
    """Evaluate a retriever callable across a labeled EvalQuery suite."""
    if k <= 0:
        raise ValueError("k must be greater than 0.")

    ranks: list[int | None] = []
    details: list[QueryEvalDetail] = []

    for item in eval_queries:
        passages = list(retrieve_fn(item.query, k))[:k]
        rank = find_first_matching_rank(
            passages,
            item.expected_substring,
            case_sensitive=item.case_sensitive,
        )
        ranks.append(rank)
        rr = (1.0 / rank) if (rank is not None and rank <= k) else 0.0
        details.append(
            QueryEvalDetail(
                query=item.query,
                expected_substring=item.expected_substring,
                found_rank=rank,
                hit_at_k=(rank is not None and rank <= k),
                reciprocal_rank=rr,
            )
        )

    return RetrievalEvalReport(
        total_queries=len(eval_queries),
        k=k,
        hit_rate_at_1=compute_hit_rate_at_k(ranks, 1),
        hit_rate_at_k=compute_hit_rate_at_k(ranks, k),
        mrr=compute_mrr(ranks, k=k),
        details=tuple(details),
    )
