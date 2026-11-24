"""Vector retrieval on pgvector (cosine distance) and storing embeddings."""

from __future__ import annotations

from app.db.client import Database
from app.retrieval.embedder import Embedder
from app.retrieval.filters import QueryFilters
from app.retrieval.keyword import Hit

_SQL = """
SELECT c.id AS chunk_id, (1 - (c.embedding <=> %(q)s::real[]::vector))::float8 AS score,
       d.doc_key, d.ticker, d.company, d.fiscal_year, d.fiscal_period, d.form_type,
       d.report_date::text AS report_date, c.section, c.page_start, c.page_end,
       c.chunk_type, c.text, c.meta
FROM chunks c JOIN documents d ON d.id = c.document_id
WHERE d.status = 'ready' AND c.embedding IS NOT NULL
  AND (%(tickers)s::text[] IS NULL OR d.ticker = ANY (%(tickers)s::text[]))
  AND (%(years)s::int[] IS NULL OR d.fiscal_year = ANY (%(years)s::int[]))
  AND (%(forms)s::text[] IS NULL OR d.form_type = ANY (%(forms)s::text[]))
ORDER BY c.embedding <=> %(q)s::real[]::vector, c.id
LIMIT %(k)s::int
"""


def vector_search(db: Database, query_embedding: list[float], *, k: int = 10,
                  filters: QueryFilters | None = None) -> list[Hit]:
    f = filters or QueryFilters()
    rows = db.query(_SQL, {
        "q": [round(x, 6) for x in query_embedding], "k": k,
        "tickers": f.tickers or None, "years": f.fiscal_years or None, "forms": f.form_types or None,
    })
    rows.sort(key=lambda r: (-r["score"], r["chunk_id"]))
    return [Hit(**{**r, "meta": r["meta"] or {}}) for r in rows]


def embed_missing(db: Database, embedder: Embedder, *, batch: int = 64) -> int:
    """Embed every chunk that has no embedding from this model yet."""
    rows = db.query(
        "SELECT id, text FROM chunks WHERE embedding IS NULL OR embedding_model IS DISTINCT FROM %(m)s::text "
        "ORDER BY id", {"m": embedder.name})
    rows.sort(key=lambda r: r["id"])
    for i in range(0, len(rows), batch):
        part = rows[i:i + batch]
        vectors = embedder.embed_passages([r["text"] for r in part])
        for r, v in zip(part, vectors):
            if len(v) != embedder.dim:
                raise ValueError(f"embedding has {len(v)} dimensions, expected {embedder.dim}")
            db.execute(
                "UPDATE chunks SET embedding = %(v)s::real[]::vector, embedding_model = %(m)s::text "
                "WHERE id = %(id)s::bigint",
                {"v": [round(x, 6) for x in v], "m": embedder.name, "id": r["id"]})
    return len(rows)
