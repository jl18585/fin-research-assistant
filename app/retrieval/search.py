"""One entry point for the three retrieval modes (plan A2): keyword, vector,
hybrid (Reciprocal Rank Fusion of the two), each with or without metadata
filters parsed from the question.

Year-filter fallback: if a company + fiscal-year filter leaves nothing, the
year is dropped and the search repeated (company and form type are kept).  A
question about "FY2023 guidance" is answered in the FY2022 report; whether the
evidence really covers the period asked about is the validator's job.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Literal

from app.db.client import Database
from app.retrieval.embedder import Embedder
from app.retrieval.filters import Company, QueryFilters, parse_query
from app.retrieval.fusion import rrf_fuse
from app.retrieval.keyword import Hit, keyword_search
from app.retrieval.vector import vector_search

Mode = Literal["keyword", "vector", "hybrid"]


@dataclass(frozen=True)
class SearchConfig:
    mode: Mode = "keyword"
    use_filters: bool = True
    k: int = 10
    candidates: int = 50            # per-ranker depth before fusion
    rrf_k: int = 60
    normalization: int = 0          # ts_rank length normalisation flag
    relax_year: bool = True
    ranker: str = "ts_rank"         # keyword ranker: "ts_rank" | "bm25"


@dataclass
class SearchResult:
    hits: list[Hit]
    parsed: QueryFilters                      # what the question refers to
    applied: QueryFilters                     # what was actually used as WHERE conditions
    year_relaxed: bool = False
    rankings: dict[str, list[int]] = field(default_factory=dict)   # chunk ids per ranker (hybrid)


def _run(db: Database, question: str, cfg: SearchConfig, filters: QueryFilters | None,
         embedder: Embedder | None, qvec: list[float] | None) -> tuple[list[Hit], dict[str, list[int]]]:
    if cfg.mode == "keyword":
        return keyword_search(db, question, k=cfg.k, filters=filters, normalization=cfg.normalization,
                              ranker=cfg.ranker), {}
    if qvec is None:
        raise ValueError(f"retrieval mode {cfg.mode!r} needs an embedder")
    if cfg.mode == "vector":
        return vector_search(db, qvec, k=cfg.k, filters=filters), {}
    kw = keyword_search(db, question, k=cfg.candidates, filters=filters, normalization=cfg.normalization,
                        ranker=cfg.ranker)
    vec = vector_search(db, qvec, k=cfg.candidates, filters=filters)
    by_id = {h.chunk_id: h for h in vec}
    by_id.update({h.chunk_id: h for h in kw})
    fused = rrf_fuse([[h.chunk_id for h in kw], [h.chunk_id for h in vec]], k=cfg.rrf_k, top_n=cfg.k)
    hits = [replace(by_id[cid], score=score) for cid, score in fused]
    return hits, {"keyword": [h.chunk_id for h in kw], "vector": [h.chunk_id for h in vec]}


def search(db: Database, question: str, cfg: SearchConfig, companies: list[Company],
           embedder: Embedder | None = None) -> SearchResult:
    parsed = parse_query(question, companies)
    qvec = embedder.embed_query(question) if (embedder is not None and cfg.mode != "keyword") else None
    if not cfg.use_filters:
        hits, rankings = _run(db, question, cfg, None, embedder, qvec)
        return SearchResult(hits, parsed, QueryFilters(), rankings=rankings)
    hits, rankings = _run(db, question, cfg, parsed, embedder, qvec)
    if hits or not (cfg.relax_year and parsed.fiscal_years):
        return SearchResult(hits, parsed, parsed, rankings=rankings)
    relaxed = QueryFilters(tickers=parsed.tickers, fiscal_years=[], fiscal_periods=parsed.fiscal_periods,
                           form_types=parsed.form_types)
    hits, rankings = _run(db, question, cfg, relaxed, embedder, qvec)
    return SearchResult(hits, parsed, relaxed, year_relaxed=True, rankings=rankings)
