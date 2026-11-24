"""Keyword retrieval on PostgreSQL full-text search (plan A2.1).

The question's lexemes are OR-ed: a natural-language question never matches a
400-token chunk on every word.  Ranking is `ts_rank` (term frequency with
optional length normalisation).  This is NOT BM25: there is no inverse
document frequency, so common words weigh as much as rare ones.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.db.client import Database
from app.retrieval.filters import Company, QueryFilters, parse_query


@dataclass(frozen=True)
class Hit:
    chunk_id: int
    score: float
    doc_key: str
    ticker: str
    company: str
    fiscal_year: int
    fiscal_period: str
    form_type: str
    report_date: str | None
    section: str
    page_start: int | None
    page_end: int | None
    chunk_type: str
    text: str
    meta: dict[str, Any]


_SQL = """
WITH q AS (
    SELECT to_tsquery('simple',
               string_agg('''' || replace(lexeme, '''', '''''') || '''', ' | ')) AS query
    FROM unnest(to_tsvector('english', %(question)s::text))
)
SELECT c.id AS chunk_id, ts_rank(c.tsv, q.query, %(norm)s::int)::float8 AS score,
       d.doc_key, d.ticker, d.company, d.fiscal_year, d.fiscal_period, d.form_type,
       d.report_date::text AS report_date, c.section, c.page_start, c.page_end,
       c.chunk_type, c.text, c.meta
FROM chunks c JOIN documents d ON d.id = c.document_id CROSS JOIN q
WHERE d.status = 'ready' AND c.tsv @@ q.query
  AND (%(tickers)s::text[] IS NULL OR d.ticker = ANY (%(tickers)s::text[]))
  AND (%(years)s::int[] IS NULL OR d.fiscal_year = ANY (%(years)s::int[]))
  AND (%(forms)s::text[] IS NULL OR d.form_type = ANY (%(forms)s::text[]))
ORDER BY score DESC, c.id
LIMIT %(k)s::int
"""


def load_companies(db: Database) -> list[Company]:
    rows = db.query("SELECT ticker, name, aliases, match_ticker FROM companies ORDER BY ticker")
    return [Company(r["ticker"], r["name"], tuple(r["aliases"] or ()), r["match_ticker"]) for r in rows]


def keyword_search(
    db: Database,
    question: str,
    *,
    k: int = 10,
    filters: QueryFilters | None = None,
    normalization: int = 1,
) -> list[Hit]:
    """Top-k chunks.  `filters=None` searches the whole corpus.
    normalization: ts_rank flag (0 = none, 1 = divide by 1 + log(length))."""
    f = filters or QueryFilters()
    rows = db.query(_SQL, {
        "question": question, "norm": normalization, "k": k,
        "tickers": f.tickers or None, "years": f.fiscal_years or None, "forms": f.form_types or None,
    })
    rows.sort(key=lambda r: (-r["score"], r["chunk_id"]))
    return [Hit(**{**r, "meta": r["meta"] or {}}) for r in rows]


def search_with_parsed_filters(db: Database, question: str, companies: list[Company], *, k: int = 10,
                               normalization: int = 1) -> tuple[list[Hit], QueryFilters]:
    f = parse_query(question, companies)
    return keyword_search(db, question, k=k, filters=f, normalization=normalization), f
