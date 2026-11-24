"""Second-stage ranking (requirement R2.5): a cross-encoder reads the question
together with each candidate chunk and scores the pair.

First-stage retrieval compares the question with a whole 400-token chunk; a
chunk whose one relevant sentence sits among unrelated ones scores low on both
BM25 and the embedding.  A cross-encoder sees question and passage together
and is much better at that, at the price of one model pass per candidate.

The model runs locally through fastembed (ONNX, CPU).  Input is truncated by
the model at 512 tokens, so a long table is judged by its title and first rows.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Protocol

RERANKERS = {
    # alias -> fastembed model name
    "minilm-l6": "Xenova/ms-marco-MiniLM-L-6-v2",
    "minilm-l12": "Xenova/ms-marco-MiniLM-L-12-v2",
    "bge-base": "BAAI/bge-reranker-base",
    "jina-turbo": "jinaai/jina-reranker-v1-turbo-en",
}
MAX_CHARS = 4000        # more than 512 tokens of any chunk; keeps tokenisation time bounded


class Reranker(Protocol):
    name: str

    def scores(self, query: str, passages: list[str]) -> list[float]: ...


class FastEmbedReranker:
    def __init__(self, alias: str) -> None:
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        self.name = RERANKERS[alias]
        self._model = TextCrossEncoder(model_name=self.name)

    def scores(self, query: str, passages: list[str]) -> list[float]:
        if not passages:
            return []
        return [float(x) for x in self._model.rerank(query, [p[:MAX_CHARS] for p in passages], batch_size=16)]


class OverlapReranker:
    """Deterministic stand-in for tests: share of the question's words found in the passage."""

    name = "overlap"

    def scores(self, query: str, passages: list[str]) -> list[float]:
        words = {w for w in query.casefold().split() if len(w) > 3}
        return [sum(1 for w in words if w in p.casefold()) / max(1, len(words)) for p in passages]


@lru_cache(maxsize=4)
def get_reranker(alias: str) -> Reranker:
    if alias == "overlap":
        return OverlapReranker()
    return FastEmbedReranker(alias)
