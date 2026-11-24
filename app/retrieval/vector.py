"""Vector retrieval on pgvector (cosine distance) and storing embeddings."""

from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np

from app.db.client import Database
from app.retrieval.embedder import Embedder
from app.retrieval.filters import QueryFilters
from app.retrieval.keyword import Hit

# {order}: with metadata filters the nearest neighbours are computed exactly over the
# filtered rows ("+ 0" keeps the planner off the HNSW index: an approximate index scan
# filtered afterwards can return far fewer than k rows when the filter is selective).
# Without filters the HNSW index is used, with ef_search raised to cover k.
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
      AND (%(docs)s::text[] IS NULL OR d.doc_key = ANY (%(docs)s::text[]))
ORDER BY {order}, c.id
LIMIT %(k)s::int
"""
_ORDER_INDEX = "c.embedding <=> %(q)s::real[]::vector"
_ORDER_EXACT = "(c.embedding <=> %(q)s::real[]::vector) + 0"


# Chunk score = the closer of its own vector and its best sentence window.  Exact, no index.
_SQL_WINDOWS = """
WITH scope AS (
    SELECT d.id FROM documents d
    WHERE d.status = 'ready'
      AND (%(tickers)s::text[] IS NULL OR d.ticker = ANY (%(tickers)s::text[]))
      AND (%(years)s::int[] IS NULL OR d.fiscal_year = ANY (%(years)s::int[]))
      AND (%(forms)s::text[] IS NULL OR d.form_type = ANY (%(forms)s::text[]))
      AND (%(docs)s::text[] IS NULL OR d.doc_key = ANY (%(docs)s::text[]))
), scored AS (
    SELECT c.id AS chunk_id, 1 - (c.embedding <=> %(q)s::real[]::vector) AS score
    FROM chunks c WHERE c.document_id IN (SELECT id FROM scope) AND c.embedding IS NOT NULL
    UNION ALL
    SELECT w.chunk_id, 1 - (w.embedding <=> %(q)s::real[]::vector) AS score
    FROM chunk_windows w WHERE w.document_id IN (SELECT id FROM scope)
), best AS (
    SELECT chunk_id, max(score) AS score FROM scored GROUP BY chunk_id
    ORDER BY max(score) DESC, chunk_id LIMIT %(k)s::int
)
SELECT c.id AS chunk_id, best.score::float8 AS score,
       d.doc_key, d.ticker, d.company, d.fiscal_year, d.fiscal_period, d.form_type,
       d.report_date::text AS report_date, c.section, c.page_start, c.page_end,
       c.chunk_type, c.text, c.meta
FROM best JOIN chunks c ON c.id = best.chunk_id JOIN documents d ON d.id = c.document_id
ORDER BY best.score DESC, c.id
"""


def vector_search(db: Database, query_embedding: list[float], *, k: int = 10,
                  filters: QueryFilters | None = None, windows: bool = False) -> list[Hit]:
    f = filters or QueryFilters()
    if windows:
        rows = db.query(_SQL_WINDOWS, {
            "q": [round(x, 6) for x in query_embedding], "k": k, "docs": f.doc_keys or None,
            "tickers": f.tickers or None, "years": f.fiscal_years or None, "forms": f.form_types or None})
        rows.sort(key=lambda r: (-r["score"], r["chunk_id"]))
        return [Hit(**{**r, "meta": r["meta"] or {}}) for r in rows]
    filtered = bool(f.tickers or f.fiscal_years or f.form_types or f.doc_keys)
    if not filtered:
        db.execute(f"SET hnsw.ef_search = {min(1000, max(100, 4 * int(k)))}")
    rows = db.query(_SQL.format(order=_ORDER_EXACT if filtered else _ORDER_INDEX), {
        "q": [round(x, 6) for x in query_embedding], "k": k,
        "tickers": f.tickers or None, "years": f.fiscal_years or None, "forms": f.form_types or None,
        "docs": f.doc_keys or None,
    })
    rows.sort(key=lambda r: (-r["score"], r["chunk_id"]))
    return [Hit(**{**r, "meta": r["meta"] or {}}) for r in rows]


class EmbeddingCache:
    """Vectors on disk, keyed by sha256(model name + text).  Embedding the V0
    corpus on a two-core CI runner takes four to eight minutes; the text of a
    chunk rarely changes between runs, so its vector does not need recomputing."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._vectors: dict[str, list[float]] = {}
        self.hits = 0
        self.misses = 0
        if self.path.exists():
            with np.load(self.path, allow_pickle=False) as data:
                keys, matrix = data["keys"], data["vectors"]
            self._vectors = {str(k): [float(x) for x in v] for k, v in zip(keys, matrix)}

    @staticmethod
    def key(model: str, text: str) -> str:
        return hashlib.sha256((model + "\n" + text).encode("utf-8")).hexdigest()

    def get(self, model: str, text: str) -> list[float] | None:
        v = self._vectors.get(self.key(model, text))
        if v is None:
            self.misses += 1
        else:
            self.hits += 1
        return v

    def put(self, model: str, text: str, vector: list[float]) -> None:
        self._vectors[self.key(model, text)] = vector

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        keys = np.array(list(self._vectors), dtype="U64")
        matrix = np.array(list(self._vectors.values()), dtype=np.float32).reshape(len(keys), -1)
        with open(self.path, "wb") as f:               # a file object: np.savez would append ".npz" to a path
            np.savez_compressed(f, keys=keys, vectors=matrix)


def embed_missing(db: Database, embedder: Embedder, *, batch: int = 64, cache: EmbeddingCache | None = None,
                  progress: bool = False) -> int:
    """Embed every chunk that has no embedding from this model yet."""
    rows = db.query(
        "SELECT id, text FROM chunks WHERE embedding IS NULL OR embedding_model IS DISTINCT FROM %(m)s::text "
        "ORDER BY id", {"m": embedder.name})
    rows.sort(key=lambda r: r["id"])

    def store(chunk_id: int, v: list[float]) -> None:
        if len(v) != embedder.dim:
            raise ValueError(f"embedding has {len(v)} dimensions, expected {embedder.dim}")
        db.execute(
            "UPDATE chunks SET embedding = %(v)s::real[]::vector, embedding_model = %(m)s::text "
            "WHERE id = %(id)s::bigint",
            {"v": [round(x, 6) for x in v], "m": embedder.name, "id": chunk_id})

    todo = []
    for r in rows:
        cached = cache.get(embedder.name, r["text"]) if cache is not None else None
        if cached is not None:
            store(r["id"], cached)
        else:
            todo.append(r)
    for n, i in enumerate(range(0, len(todo), batch), start=1):
        part = todo[i:i + batch]
        vectors = embedder.embed_passages([r["text"] for r in part])
        for r, v in zip(part, vectors):
            store(r["id"], v)
            if cache is not None:
                cache.put(embedder.name, r["text"], v)
        if cache is not None and n % 25 == 0:        # a long run that dies keeps what it has computed
            cache.save()
        if progress and n % 10 == 0:
            print(f"  embedded {min(i + batch, len(todo))} / {len(todo)}", flush=True)
    if cache is not None and todo:
        cache.save()
    return len(rows)


def embed_windows(db: Database, embedder: Embedder, *, batch: int = 64, cache: EmbeddingCache | None = None,
                  progress: bool = False, chunk_batch: int = 400) -> dict[str, int]:
    """Create and embed sentence windows (migration 0004) for every text chunk that has
    none from this model yet.  Idempotent; windows of a chunk are written together."""
    from app.ingest.chunking import sentence_windows

    db.execute("DELETE FROM chunk_windows WHERE embedding_model IS DISTINCT FROM %(m)s::text", {"m": embedder.name})
    rows = db.query(
        "SELECT c.id, c.document_id, c.text FROM chunks c WHERE c.chunk_type = 'text' "
        "AND NOT EXISTS (SELECT 1 FROM chunk_windows w WHERE w.chunk_id = c.id) ORDER BY c.id")
    stats = {"chunks": 0, "windows": 0, "computed": 0, "reused": 0}
    for start in range(0, len(rows), chunk_batch):
        part = rows[start:start + chunk_batch]
        items: list[tuple[int, int, int, str]] = []         # chunk id, document id, seq, text
        for r in part:
            for seq, text in enumerate(sentence_windows(r["text"])):
                items.append((r["id"], r["document_id"], seq, text))
        vectors: dict[int, list[float]] = {}
        todo: list[int] = []
        for i, item in enumerate(items):
            cached = cache.get(embedder.name, item[3]) if cache is not None else None
            if cached is not None:
                vectors[i] = cached
            else:
                todo.append(i)
        for j in range(0, len(todo), batch):
            idx = todo[j:j + batch]
            for i, v in zip(idx, embedder.embed_passages([items[i][3] for i in idx])):
                if len(v) != embedder.dim:
                    raise ValueError(f"embedding has {len(v)} dimensions, expected {embedder.dim}")
                vectors[i] = v
                if cache is not None:
                    cache.put(embedder.name, items[i][3], v)
        db.copy_rows("chunk_windows", ["chunk_id", "document_id", "seq", "text", "embedding", "embedding_model"],
                     ([c, d, seq, text, "[" + ",".join(f"{x:.6f}" for x in vectors[i]) + "]", embedder.name]
                      for i, (c, d, seq, text) in enumerate(items)))
        stats["chunks"] += len(part)
        stats["windows"] += len(items)
        stats["computed"] += len(todo)
        stats["reused"] += len(items) - len(todo)
        if cache is not None and todo and (start // chunk_batch) % 5 == 4:
            cache.save()
        if progress:
            print(f"  windows: {min(start + chunk_batch, len(rows))} / {len(rows)} text chunks, "
                  f"{stats['windows']} windows ({stats['computed']} computed)", flush=True)
    if cache is not None and stats["computed"]:
        cache.save()
    return stats
