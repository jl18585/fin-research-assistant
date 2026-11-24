"""One entry point for the three retrieval modes (plan A2): keyword, vector,
hybrid (Reciprocal Rank Fusion of the two), each with or without metadata
filters parsed from the question.

Two ways to turn the parsed question into a filter (`SearchConfig.scope`):

- "fields" (V0): company, fiscal year and form type as separate conditions.
- "report" (V1): the filings the question is about are worked out first
  (`filters.resolve_scope`): the annual report for a fiscal year, the quarterly
  report when a quarter is named, the previous annual report plus this year's
  10-Qs for a year still in progress.

Fallback for both: if the company + period leaves nothing, the period is
dropped and the search repeated over the company's filings.  Whether the
evidence really covers the period asked about is the validator's job.

Optional second stage (`SearchConfig.rerank`): the first `rerank_candidates`
results are re-scored by a cross-encoder (`app.retrieval.rerank`).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Literal

from app.db.client import Database
from app.retrieval.embedder import Embedder
from app.retrieval.filters import Company, QueryFilters, parse_query, resolve_scope
from app.retrieval.fusion import rrf_fuse
from app.retrieval.keyword import Hit, keyword_search, load_documents
from app.retrieval.rerank import Reranker, get_reranker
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
    scope: str = "fields"           # "fields" | "report" (see module docstring)
    dense: str = "chunk"            # "chunk": one vector per chunk | "window": also its sentence windows
    rerank: str | None = None       # alias in app.retrieval.rerank.RERANKERS
    rerank_candidates: int = 50     # how many first-stage results the cross-encoder reads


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
        return vector_search(db, qvec, k=cfg.k, filters=filters, windows=cfg.dense == "window"), {}
    kw = keyword_search(db, question, k=cfg.candidates, filters=filters, normalization=cfg.normalization,
                        ranker=cfg.ranker)
    vec = vector_search(db, qvec, k=cfg.candidates, filters=filters, windows=cfg.dense == "window")
    by_id = {h.chunk_id: h for h in vec}
    by_id.update({h.chunk_id: h for h in kw})
    fused = rrf_fuse([[h.chunk_id for h in kw], [h.chunk_id for h in vec]], k=cfg.rrf_k, top_n=cfg.k)
    hits = [replace(by_id[cid], score=score) for cid, score in fused]
    return hits, {"keyword": [h.chunk_id for h in kw], "vector": [h.chunk_id for h in vec]}


def _first_stage(db: Database, question: str, cfg: SearchConfig, companies: list[Company],
                 embedder: Embedder | None) -> SearchResult:
    parsed = parse_query(question, companies)
    qvec = embedder.embed_query(question) if (embedder is not None and cfg.mode != "keyword") else None
    if not cfg.use_filters:
        hits, rankings = _run(db, question, cfg, None, embedder, qvec)
        return SearchResult(hits, parsed, QueryFilters(), rankings=rankings)
    company_only = QueryFilters(tickers=parsed.tickers)
    if cfg.scope == "report":
        docs = resolve_scope(parsed, load_documents(db))
        if docs is None:
            hits, rankings = _run(db, question, cfg, None, embedder, qvec)
            return SearchResult(hits, parsed, QueryFilters(), rankings=rankings)
        if docs:
            applied = QueryFilters(doc_keys=docs)
            hits, rankings = _run(db, question, cfg, applied, embedder, qvec)
            if hits:
                return SearchResult(hits, parsed, applied, rankings=rankings)
        # company not in the corpus: nothing, as before; period not in the corpus: the company's filings
        if not parsed.tickers or not cfg.relax_year:
            return SearchResult([], parsed, QueryFilters(doc_keys=docs))
        hits, rankings = _run(db, question, cfg, company_only, embedder, qvec)
        return SearchResult(hits, parsed, company_only, year_relaxed=bool(parsed.fiscal_years), rankings=rankings)
    if cfg.scope != "fields":
        raise ValueError(f"unknown scope {cfg.scope!r}")
    hits, rankings = _run(db, question, cfg, parsed, embedder, qvec)
    if hits or not (cfg.relax_year and parsed.fiscal_years):
        return SearchResult(hits, parsed, parsed, rankings=rankings)
    relaxed = QueryFilters(tickers=parsed.tickers, fiscal_years=[], fiscal_periods=parsed.fiscal_periods,
                           form_types=parsed.form_types)
    hits, rankings = _run(db, question, cfg, relaxed, embedder, qvec)
    return SearchResult(hits, parsed, relaxed, year_relaxed=True, rankings=rankings)


def search(db: Database, question: str, cfg: SearchConfig, companies: list[Company],
           embedder: Embedder | None = None, reranker: Reranker | None = None) -> SearchResult:
    if cfg.rerank is None:
        return _first_stage(db, question, cfg, companies, embedder)
    depth = max(cfg.k, cfg.rerank_candidates)
    found = _first_stage(db, question, replace(cfg, k=depth), companies, embedder)
    model = reranker or get_reranker(cfg.rerank)
    head, tail = found.hits[:cfg.rerank_candidates], found.hits[cfg.rerank_candidates:]
    scores = model.scores(question, [h.text for h in head])
    order = sorted(range(len(head)), key=lambda i: (-scores[i], i))
    found.rankings["first_stage"] = [h.chunk_id for h in found.hits]
    found.hits = ([replace(head[i], score=scores[i]) for i in order] + tail)[:cfg.k]
    return found
