"""Keyword retrieval on PostgreSQL full-text search (plan A2.1).

The question's lexemes are OR-ed: a natural-language question never matches a
400-token chunk on every word.  Two rankers:

- "ts_rank": PostgreSQL's term-frequency rank with optional length normalisation.
  No inverse document frequency, so "company" weighs as much as "restructuring".
  Good enough on 4 filings, not on 70 (V1 dev split: evidence in the top 10 for
  6 of 28 questions).
- "bm25": Okapi BM25 computed in SQL from the same tsvector column.  Term
  frequency is the number of positions of a lexeme in the chunk, document length
  is the chunk's token count, and document frequencies are counted over the
  chunks that pass the metadata filters -- inside one company's filings the
  company name is in every chunk and should count for nothing.
"""

from __future__ import annotations

import os

from dataclasses import dataclass
from typing import Any

from app.db.client import Database
from app.retrieval.filters import Company, DocInfo, QueryFilters, parse_query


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
      AND (%(docs)s::text[] IS NULL OR d.doc_key = ANY (%(docs)s::text[]))
ORDER BY score DESC, c.id
LIMIT %(k)s::int
"""


BM25_K1 = 1.2
BM25_B = 0.75

_SQL_BM25 = """
WITH ql AS (
    SELECT DISTINCT lexeme FROM unnest(to_tsvector('english', %(question)s::text))
), q AS (
    SELECT to_tsquery('simple',
               string_agg('''' || replace(lexeme, '''', '''''') || '''', ' | ')) AS query
    FROM ql
), scope AS (
    SELECT c.id, c.tsv, c.n_tokens
    FROM chunks c JOIN documents d ON d.id = c.document_id
    WHERE d.status = 'ready'
      AND (%(tickers)s::text[] IS NULL OR d.ticker = ANY (%(tickers)s::text[]))
      AND (%(years)s::int[] IS NULL OR d.fiscal_year = ANY (%(years)s::int[]))
      AND (%(forms)s::text[] IS NULL OR d.form_type = ANY (%(forms)s::text[]))
      AND (%(docs)s::text[] IS NULL OR d.doc_key = ANY (%(docs)s::text[]))
), stats AS (
    SELECT count(*)::float8 AS n, NULLIF(avg(n_tokens), 0)::float8 AS avgdl FROM scope
), tf AS (
    SELECT s.id, s.n_tokens, u.lexeme, cardinality(u.positions)::float8 AS tf
    FROM scope s CROSS JOIN q CROSS JOIN LATERAL unnest(s.tsv) AS u
    WHERE s.tsv @@ q.query AND u.lexeme IN (SELECT lexeme FROM ql)
), df AS (
    SELECT lexeme, count(*)::float8 AS df FROM tf GROUP BY lexeme
), scored AS (
    SELECT tf.id,
           sum(ln(1 + (stats.n - df.df + 0.5) / (df.df + 0.5))
               * tf.tf * (%(k1)s::float8 + 1)
               / (tf.tf + %(k1)s::float8 * (1 - %(b)s::float8 + %(b)s::float8 * tf.n_tokens / stats.avgdl))) AS score
    FROM tf JOIN df USING (lexeme) CROSS JOIN stats
    GROUP BY tf.id
    ORDER BY score DESC, tf.id
    LIMIT %(k)s::int
)
SELECT c.id AS chunk_id, scored.score::float8 AS score,
       d.doc_key, d.ticker, d.company, d.fiscal_year, d.fiscal_period, d.form_type,
       d.report_date::text AS report_date, c.section, c.page_start, c.page_end,
       c.chunk_type, c.text, c.meta
FROM scored JOIN chunks c ON c.id = scored.id JOIN documents d ON d.id = c.document_id
ORDER BY scored.score DESC, c.id
"""

# The same ranking from the stored term frequencies (migration 0006) instead of unpacking each
# candidate's tsvector.  Same inputs, same formula, same scores; FRA_BM25=unnest selects the first
# implementation, which is kept for comparison.
_SQL_BM25_TERMS = _SQL_BM25.replace(
    """    SELECT c.id, c.tsv, c.n_tokens
    FROM chunks c""", """    SELECT c.id, c.n_tokens
    FROM chunks c""").replace(
    """    SELECT s.id, s.n_tokens, u.lexeme, cardinality(u.positions)::float8 AS tf
    FROM scope s CROSS JOIN q CROSS JOIN LATERAL unnest(s.tsv) AS u
    WHERE s.tsv @@ q.query AND u.lexeme IN (SELECT lexeme FROM ql)""",
    """    SELECT s.id, s.n_tokens, t.lexeme, t.tf::float8 AS tf
    FROM scope s JOIN chunk_terms t ON t.chunk_id = s.id
    WHERE t.lexeme IN (SELECT lexeme FROM ql)""")
assert "chunk_terms" in _SQL_BM25_TERMS and "unnest(s.tsv)" not in _SQL_BM25_TERMS
BM25_SOURCE = os.environ.get("FRA_BM25", "terms")          # terms | unnest


def load_documents(db: Database) -> list[DocInfo]:
    """The filings that can be searched, for `filters.resolve_scope`."""
    return [DocInfo(r["doc_key"], r["ticker"], int(r["fiscal_year"]), r["fiscal_period"], r["form_type"], r["report_date"])
            for r in db.query("SELECT doc_key, ticker, fiscal_year, fiscal_period, form_type, report_date::text AS report_date "
                              "FROM documents WHERE status = 'ready' ORDER BY doc_key")]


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
    ranker: str = "ts_rank",
) -> list[Hit]:
    """Top-k chunks.  `filters=None` searches the whole corpus.
    ranker: "ts_rank" or "bm25".
    normalization: ts_rank flag (0 = none, 1 = divide by 1 + log(length)); ignored by bm25."""
    f = filters or QueryFilters()
    params = {"question": question, "k": k, "docs": f.doc_keys or None,
              "tickers": f.tickers or None, "years": f.fiscal_years or None, "forms": f.form_types or None}
    if ranker == "bm25":
        rows = db.query(_SQL_BM25 if BM25_SOURCE == "unnest" else _SQL_BM25_TERMS, {**params, "k1": BM25_K1, "b": BM25_B})
    elif ranker == "ts_rank":
        rows = db.query(_SQL, {**params, "norm": normalization})
    else:
        raise ValueError(f"unknown keyword ranker {ranker!r}")
    rows.sort(key=lambda r: (-r["score"], r["chunk_id"]))
    return [Hit(**{**r, "meta": r["meta"] or {}}) for r in rows]


def search_with_parsed_filters(db: Database, question: str, companies: list[Company], *, k: int = 10,
                               normalization: int = 1) -> tuple[list[Hit], QueryFilters]:
    f = parse_query(question, companies)
    return keyword_search(db, question, k=k, filters=f, normalization=normalization), f
