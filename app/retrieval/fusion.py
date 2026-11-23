"""Reciprocal Rank Fusion for hybrid retrieval.

score(d) = sum over rankings r of  w_r / (k + rank_r(d)),  rank starting at 1.
k = 60 is the constant from Cormack et al. (2009); the plan allows 50-60.
"""

from __future__ import annotations

from typing import Hashable, Sequence, TypeVar

T = TypeVar("T", bound=Hashable)


def rrf_fuse(
    rankings: Sequence[Sequence[T]],
    *,
    k: int = 60,
    weights: Sequence[float] | None = None,
    top_n: int | None = None,
) -> list[tuple[T, float]]:
    """Fuse ranked id lists (best first).  Returns [(id, score)] best first.

    Ties are broken by the best individual rank, then by first appearance, so
    the output is deterministic.  A duplicate id inside one ranking counts
    only at its best position.
    """
    if k <= 0:
        raise ValueError("k must be positive")
    if weights is None:
        weights = [1.0] * len(rankings)
    if len(weights) != len(rankings):
        raise ValueError("one weight per ranking is required")
    scores: dict[T, float] = {}
    best_rank: dict[T, int] = {}
    order: dict[T, int] = {}
    for ranking, w in zip(rankings, weights):
        seen: set[T] = set()
        for rank, item in enumerate(ranking, start=1):
            if item in seen:
                continue
            seen.add(item)
            scores[item] = scores.get(item, 0.0) + w / (k + rank)
            best_rank[item] = min(best_rank.get(item, rank), rank)
            order.setdefault(item, len(order))
    fused = sorted(scores, key=lambda d: (-scores[d], best_rank[d], order[d]))
    if top_n is not None:
        fused = fused[:top_n]
    return [(d, scores[d]) for d in fused]
