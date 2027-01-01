"""Reading the corpus: which filings there are, the passages behind a citation, search without a model."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from app.db.client import Database
from app.retrieval.keyword import load_companies
from app.retrieval.search import search
from app.service.questions import Runtime, check_question

SNIPPET_CHARS = 1200


def list_documents(db: Database) -> list[dict[str, Any]]:
    return db.query(
        "SELECT d.doc_key, d.company, d.ticker, d.form_type, d.fiscal_year, d.fiscal_period, "
        "d.report_date::text AS report_date, d.source_url, count(c.id)::int AS passages "
        "FROM documents d LEFT JOIN chunks c ON c.document_id = d.id WHERE d.status = 'ready' "
        "GROUP BY d.id ORDER BY d.company, d.fiscal_year, d.fiscal_period, d.doc_key")


def get_passage(db: Database, chunk_id: int) -> dict[str, Any] | None:
    rows = db.query(
        "SELECT c.id AS chunk_id, d.doc_key AS doc, d.company, d.form_type, d.fiscal_year, d.fiscal_period, "
        "d.source_url, c.section, c.page_start, c.chunk_type AS type, c.text "
        "FROM chunks c JOIN documents d ON d.id = c.document_id "
        "WHERE c.id = %(id)s::bigint AND d.status = 'ready'", {"id": chunk_id})
    return rows[0] if rows else None


def search_passages(db: Database, rt: Runtime, query: Any, limit: int) -> dict[str, Any]:
    """The service's own retrieval, without the steps that call the model."""
    q = check_question(query)
    cfg = replace(rt.config.search, k=limit, expand=False, statements=False)
    found = search(db, q, cfg, load_companies(db), rt.embedder)
    return {"query": q, "mode": cfg.mode, "filings_searched": list(found.applied.doc_keys or []),
            "results": [{"chunk_id": h.chunk_id, "doc": h.doc_key, "company": h.company, "form_type": h.form_type,
                         "fiscal_year": h.fiscal_year, "fiscal_period": h.fiscal_period, "section": h.section,
                         "type": h.chunk_type, "text": h.text[:SNIPPET_CHARS], "truncated": len(h.text) > SNIPPET_CHARS}
                        for h in found.hits[:limit]]}
