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

Optional extra queries (`SearchConfig.expand`): the model writes three more
search queries for the question (`app.retrieval.expand`); every query is run
through the same rankers and all rankings are fused with RRF.

Optional second stage (`SearchConfig.rerank`): the first `rerank_candidates`
results are re-scored by a cross-encoder (`app.retrieval.rerank`).
"""

from __future__ import annotations

import dataclasses

from dataclasses import dataclass, field, replace
from typing import Callable, Literal

from app.db.client import Database
from app.retrieval.embedder import Embedder
from app.retrieval.filters import Company, QueryFilters, parse_query, resolve_scope
from app.retrieval.fusion import rrf_fuse
from app.retrieval.keyword import Hit, keyword_search, load_documents
from app.retrieval.rerank import Reranker, get_reranker
from app.retrieval.statements import STATEMENT_DOCS_MAX, statement_hits
from app.retrieval.vector import vector_search
from app.trace import span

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
    expand: bool = False            # also search with queries the model writes for the question
    rerank: str | None = None       # alias in app.retrieval.rerank.RERANKERS
    rerank_candidates: int = 50     # how many first-stage results the cross-encoder reads
    statements: bool = False        # put the filing's three primary statements in front of the ranked chunks
    statement_docs: int = STATEMENT_DOCS_MAX   # ... when the question is scoped to at most this many filings
    across_filings: bool = False    # scope rules for questions that need several filings (filters.resolve_scope)
    docs: tuple[str, ...] = ()      # the caller names the filings to search ("ask about this document"); no scope rules
    per_doc: bool = False           # with several filings in scope, take the ranked chunks from them in turn


@dataclass
class SearchResult:
    hits: list[Hit]
    parsed: QueryFilters                      # what the question refers to
    applied: QueryFilters                     # what was actually used as WHERE conditions
    year_relaxed: bool = False
    rankings: dict[str, list[int]] = field(default_factory=dict)   # chunk ids per ranker (hybrid)
    queries: list[str] = field(default_factory=list)               # extra queries used (expand)


def _run(db: Database, question: str, cfg: SearchConfig, filters: QueryFilters | None,
         embedder: Embedder | None, qvec: list[float] | None,
         extra: list[str] | None = None) -> tuple[list[Hit], dict[str, list[int]]]:
    if extra:
        return _run_many(db, [question] + extra, cfg, filters, embedder, qvec)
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


def _run_many(db: Database, queries: list[str], cfg: SearchConfig, filters: QueryFilters | None,
              embedder: Embedder | None, qvec: list[float] | None) -> tuple[list[Hit], dict[str, list[int]]]:
    """Every query through every ranker of the mode, all rankings fused.  queries[0] is the question."""
    if cfg.mode != "keyword" and (embedder is None or qvec is None):
        raise ValueError(f"retrieval mode {cfg.mode!r} needs an embedder")
    by_id: dict[int, Hit] = {}
    rankings: dict[str, list[int]] = {}
    for i, q in enumerate(queries):
        if cfg.mode in ("keyword", "hybrid"):
            kw = keyword_search(db, q, k=cfg.candidates, filters=filters, normalization=cfg.normalization,
                                ranker=cfg.ranker)
            rankings[f"keyword:{i}"] = [h.chunk_id for h in kw]
            by_id.update({h.chunk_id: h for h in kw})
        if cfg.mode in ("vector", "hybrid"):
            assert embedder is not None and qvec is not None
            v = qvec if i == 0 else embedder.embed_query(q)
            vec = vector_search(db, v, k=cfg.candidates, filters=filters, windows=cfg.dense == "window")
            rankings[f"vector:{i}"] = [h.chunk_id for h in vec]
            for h in vec:
                by_id.setdefault(h.chunk_id, h)
    fused = rrf_fuse(list(rankings.values()), k=cfg.rrf_k, top_n=cfg.k)
    return [replace(by_id[cid], score=score) for cid, score in fused], rankings


_SQL_REST_OF_DOCS = """
SELECT c.id AS chunk_id, 0.0::float8 AS score,
       d.doc_key, d.ticker, d.company, d.fiscal_year, d.fiscal_period, d.form_type,
       d.report_date::text AS report_date, c.section, c.page_start, c.page_end,
       c.chunk_type, c.text, c.meta
FROM chunks c JOIN documents d ON d.id = c.document_id
WHERE d.status = 'ready' AND d.doc_key = ANY (%(docs)s::text[])
ORDER BY d.doc_key, c.seq
LIMIT 200
"""


def _first_stage(db: Database, question: str, cfg: SearchConfig, companies: list[Company],
                 embedder: Embedder | None, extra: list[str] | None = None) -> SearchResult:
    with span("parse"):
        parsed = parse_query(question, companies)
    qvec = embedder.embed_query(question) if (embedder is not None and cfg.mode != "keyword") else None
    if not cfg.use_filters:
        hits, rankings = _run(db, question, cfg, None, embedder, qvec, extra)
        return SearchResult(hits, parsed, QueryFilters(), rankings=rankings)
    if cfg.docs:
        applied = QueryFilters(doc_keys=list(cfg.docs))
        hits, rankings = _run(db, question, cfg, applied, embedder, qvec, extra)
        if len(hits) < cfg.k:
            # the named filings are short enough to be read whole: add what the ranking left out, in
            # document order (keyword ranking returns only chunks that share a word with the question,
            # which can leave out the very table a question about "the change" is asking of)
            have = {h.chunk_id for h in hits}
            rest = [Hit(**{**r, "meta": r["meta"] or {}}) for r in db.query(_SQL_REST_OF_DOCS, {"docs": list(cfg.docs)})
                    if r["chunk_id"] not in have]
            hits = hits + rest[: cfg.k - len(hits)]
            rankings = {**rankings, "rest_of_named_docs": [h.chunk_id for h in rest[: cfg.k - len(have)]]}
        return SearchResult(hits, parsed, applied, rankings=rankings)
    company_only = QueryFilters(tickers=parsed.tickers)
    if cfg.scope == "report":
        docs = resolve_scope(parsed, load_documents(db), across_filings=cfg.across_filings)
        if docs is None:
            hits, rankings = _run(db, question, cfg, None, embedder, qvec, extra)
            return SearchResult(hits, parsed, QueryFilters(), rankings=rankings)
        if docs:
            applied = QueryFilters(doc_keys=docs)
            hits, rankings = _run(db, question, cfg, applied, embedder, qvec, extra)
            if hits:
                return SearchResult(hits, parsed, applied, rankings=rankings)
        # company not in the corpus: nothing, as before; period not in the corpus: the company's filings
        if not parsed.tickers or not cfg.relax_year:
            return SearchResult([], parsed, QueryFilters(doc_keys=docs))
        hits, rankings = _run(db, question, cfg, company_only, embedder, qvec, extra)
        return SearchResult(hits, parsed, company_only, year_relaxed=bool(parsed.fiscal_years), rankings=rankings)
    if cfg.scope != "fields":
        raise ValueError(f"unknown scope {cfg.scope!r}")
    hits, rankings = _run(db, question, cfg, parsed, embedder, qvec, extra)
    if hits or not (cfg.relax_year and parsed.fiscal_years):
        return SearchResult(hits, parsed, parsed, rankings=rankings)
    relaxed = QueryFilters(tickers=parsed.tickers, fiscal_years=[], fiscal_periods=parsed.fiscal_periods,
                           form_types=parsed.form_types)
    hits, rankings = _run(db, question, cfg, relaxed, embedder, qvec, extra)
    return SearchResult(hits, parsed, relaxed, year_relaxed=True, rankings=rankings)


def _in_turn(hits: list[Hit], k: int) -> list[Hit]:
    """The first k hits taking one filing after another, each filing's hits in ranked order.  With
    two companies in scope a plain top-k is often all from one of them."""
    queues: dict[str, list[Hit]] = {}
    for h in hits:
        queues.setdefault(h.doc_key, []).append(h)
    out: list[Hit] = []
    while len(out) < k and any(queues.values()):
        for q in queues.values():
            if q and len(out) < k:
                out.append(q.pop(0))
    return out


def search(db: Database, question: str, cfg: SearchConfig, companies: list[Company],
           embedder: Embedder | None = None, reranker: Reranker | None = None,
           expander: Callable[[str], list[str]] | None = None) -> SearchResult:
    deep = cfg.per_doc and cfg.rerank is None
    found = _search(db, question, dataclasses.replace(cfg, k=max(cfg.k, cfg.candidates)) if deep else cfg,
                    companies, embedder, reranker, expander)
    docs = found.applied.doc_keys or []
    if deep:
        found.hits = _in_turn(found.hits, cfg.k) if len(docs) > 1 else found.hits[: cfg.k]
    if cfg.statements and found.hits and 0 < len(docs) <= cfg.statement_docs:
        # numeric questions need the statements, and text search ranks them badly (see statements.py).
        # They go in front, in addition to the k ranked chunks, so a context cut drops ranked tail first.
        pinned = statement_hits(db, list(docs))
        ids = {h.chunk_id for h in pinned}
        found.rankings["statements"] = [h.chunk_id for h in pinned]
        found.hits = pinned + [h for h in found.hits if h.chunk_id not in ids]
    return found


def _search(db: Database, question: str, cfg: SearchConfig, companies: list[Company],
            embedder: Embedder | None = None, reranker: Reranker | None = None,
            expander: Callable[[str], list[str]] | None = None) -> SearchResult:
    extra: list[str] = []
    if cfg.expand:
        if expander is None:
            raise ValueError("this configuration expands the query and needs an expander (a model client)")
        with span("model"):
            extra = expander(question)
    if cfg.rerank is None:
        found = _first_stage(db, question, cfg, companies, embedder, extra)
        found.queries = extra
        return found
    depth = max(cfg.k, cfg.rerank_candidates)
    found = _first_stage(db, question, replace(cfg, k=depth), companies, embedder, extra)
    found.queries = extra
    model = reranker or get_reranker(cfg.rerank)
    head, tail = found.hits[:cfg.rerank_candidates], found.hits[cfg.rerank_candidates:]
    with span("rerank"):
        scores = model.scores(question, [h.text for h in head])
    order = sorted(range(len(head)), key=lambda i: (-scores[i], i))
    found.rankings["first_stage"] = [h.chunk_id for h in found.hits]
    found.hits = ([replace(head[i], score=scores[i]) for i in order] + tail)[:cfg.k]
    return found
