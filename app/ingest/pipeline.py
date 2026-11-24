"""Ingest one filing: hash -> de-duplicate -> parse -> chunk -> store.

Idempotent on file content: a file whose sha256 is already stored with status
`ready` is skipped, so re-running an ingest never adds rows.  A document row
is written as `processing` before parsing and flipped to `ready` only after
its chunks are stored; a crash in between leaves a `processing` row that the
next run cleans up and redoes.
"""

from __future__ import annotations

import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.db.client import Database
from app.ingest.chunking import chunk_blocks
from app.ingest.dedupe import drop_exact_repeats, sha256_file, text_hash


@dataclass(frozen=True)
class DocMeta:
    doc_key: str
    company: str
    ticker: str
    form_type: str
    fiscal_year: int
    fiscal_period: str
    report_date: str | None
    source_format: str                    # pdf | html
    source_url: str | None = None
    aliases: tuple[str, ...] = ()
    match_ticker: bool = True


@dataclass
class IngestResult:
    doc_key: str
    status: str                           # ingested | skipped_duplicate | failed
    document_id: int | None = None
    n_chunks: int = 0
    seconds: float = 0.0
    error: str | None = None
    stats: dict[str, Any] = field(default_factory=dict)


CHUNK_PARAMS: dict[str, int] = {"target_tokens": 400, "max_tokens": 500, "overlap_tokens": 50, "table_hard_max": 3000}


def _parse(path: Path, source_format: str):  # type: ignore[no-untyped-def]
    if source_format == "pdf":
        from app.ingest.pdf_parser import parse_pdf
        return parse_pdf(path)
    if source_format == "html":
        from app.ingest.html_parser import parse_html
        return parse_html(path)
    raise ValueError(f"unsupported source format: {source_format}")


def ingest_document(db: Database, path: str | Path, meta: DocMeta) -> IngestResult:
    t0 = time.time()
    path = Path(path)
    sha = sha256_file(path)

    db.execute(
        "INSERT INTO companies (ticker, name, aliases, match_ticker) "
        "VALUES (%(ticker)s::text, %(name)s::text, %(aliases)s::text[], %(mt)s::boolean) "
        "ON CONFLICT (ticker) DO UPDATE SET name = EXCLUDED.name, aliases = EXCLUDED.aliases, "
        "match_ticker = EXCLUDED.match_ticker",
        {"ticker": meta.ticker, "name": meta.company, "aliases": list(meta.aliases), "mt": meta.match_ticker})

    same = db.query("SELECT id, status, doc_key FROM documents WHERE sha256 = %(sha)s::text", {"sha": sha})
    if same and same[0]["status"] == "ready":
        return IngestResult(meta.doc_key, "skipped_duplicate", document_id=same[0]["id"],
                            seconds=time.time() - t0)

    params = {
        "doc_key": meta.doc_key, "company": meta.company, "ticker": meta.ticker,
        "form_type": meta.form_type, "fy": meta.fiscal_year, "fp": meta.fiscal_period,
        "report_date": meta.report_date, "source_url": meta.source_url,
        "source_format": meta.source_format, "sha": sha,
    }
    if same:                                   # left over from an interrupted or failed run
        doc_id = same[0]["id"]
        db.execute("DELETE FROM chunks WHERE document_id = %(id)s::bigint", {"id": doc_id})
        db.execute("UPDATE documents SET status = 'processing', error = NULL, updated_at = now() "
                   "WHERE id = %(id)s::bigint", {"id": doc_id})
    else:
        # same report, new file content -> new version of the same document row
        rows = db.query(
            "INSERT INTO documents (doc_key, company, ticker, form_type, fiscal_year, fiscal_period, "
            "report_date, source_url, source_format, sha256) VALUES (%(doc_key)s::text, %(company)s::text, "
            "%(ticker)s::text, %(form_type)s::text, %(fy)s::int, %(fp)s::text, %(report_date)s::date, "
            "%(source_url)s::text, %(source_format)s::text, %(sha)s::text) "
            "ON CONFLICT (doc_key) DO UPDATE SET sha256 = EXCLUDED.sha256, version = documents.version + 1, "
            "status = 'processing', error = NULL, source_url = EXCLUDED.source_url, updated_at = now() "
            "RETURNING id, version", params)
        doc_id = rows[0]["id"]
        if rows[0]["version"] > 1:
            db.execute("DELETE FROM chunks WHERE document_id = %(id)s::bigint", {"id": doc_id})

    try:
        parsed = _parse(path, meta.source_format)
        chunks = chunk_blocks(
            parsed.blocks, target_tokens=CHUNK_PARAMS["target_tokens"], max_tokens=CHUNK_PARAMS["max_tokens"],
            overlap_tokens=CHUNK_PARAMS["overlap_tokens"], table_hard_max=CHUNK_PARAMS["table_hard_max"])
        keep = set(drop_exact_repeats([c.text for c in chunks]))
        kept = [c for i, c in enumerate(chunks) if i in keep]
        for seq, c in enumerate(kept):
            c.seq = seq
        db.copy_rows(
            "chunks",
            ["document_id", "seq", "section", "page_start", "page_end", "para_start", "para_end",
             "chunk_type", "table_part", "text", "n_tokens", "text_hash", "meta"],
            ([doc_id, c.seq, c.section, c.page_start, c.page_end, c.para_start, c.para_end,
              c.chunk_type, c.table_part, c.text, c.n_tokens, text_hash(c.text), c.meta] for c in kept),
        )
        stats = dict(parsed.stats)
        stats.update({
            "n_chunks": len(kept), "n_chunks_dropped_exact_repeat": len(chunks) - len(kept),
            "n_table_chunks": sum(1 for c in kept if c.chunk_type == "table"),
            "n_split_table_chunks": sum(1 for c in kept if c.table_part is not None),
            "n_chunks_without_section": sum(1 for c in kept if not c.section),
            "chunk_params": CHUNK_PARAMS, "parse_seconds": round(time.time() - t0, 1),
        })
        db.execute(
            "UPDATE documents SET status = 'ready', n_pages = %(n)s::int, parser = %(parser)s::text, "
            "parse_stats = %(stats)s::jsonb, updated_at = now() WHERE id = %(id)s::bigint",
            {"n": parsed.n_pages or None, "parser": f"{stats['parser']}/{stats['parser_version']}",
             "stats": stats, "id": doc_id})
        return IngestResult(meta.doc_key, "ingested", doc_id, len(kept), time.time() - t0, stats=stats)
    except Exception as exc:                      # recorded, then reported to the caller
        err = f"{type(exc).__name__}: {exc}"
        db.execute("DELETE FROM chunks WHERE document_id = %(id)s::bigint", {"id": doc_id})
        db.execute("UPDATE documents SET status = 'failed', error = %(e)s::text, updated_at = now() "
                   "WHERE id = %(id)s::bigint", {"e": err + "\n" + traceback.format_exc()[-2000:], "id": doc_id})
        return IngestResult(meta.doc_key, "failed", doc_id, seconds=time.time() - t0, error=err)
