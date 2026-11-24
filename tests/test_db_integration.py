"""Database layer, ingestion and keyword retrieval against a real PostgreSQL.

Runs only when FRA_TEST_DATABASE_URL points at a server (CI provides one).
Each test session works in its own schema, which is dropped afterwards, so a
development database is not disturbed.  The backend under test is whatever
`connect()` picks, or FRA_DB_BACKEND.
"""

import os
import uuid
from urllib.parse import quote

import pytest

from app.db.client import DatabaseError, connect
from app.db.migrate import migrate
from app.ingest import pipeline
from app.ingest.chunking import Block
from app.ingest.pdf_parser import ParsedDocument
from app.ingest.pipeline import DocMeta, ingest_document
from app.retrieval.filters import QueryFilters
from app.retrieval.keyword import keyword_search, load_companies

URL = os.environ.get("FRA_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="FRA_TEST_DATABASE_URL not set")


@pytest.fixture(scope="module")
def db():
    schema = "t_" + uuid.uuid4().hex[:12]
    admin = connect(URL)
    admin.run_script(f"CREATE SCHEMA {schema};")
    sep = "&" if "?" in URL else "?"
    scoped = connect(URL + sep + "options=" + quote(f"-csearch_path={schema},public"))
    try:
        yield scoped
    finally:
        scoped.close()
        admin.run_script(f"DROP SCHEMA {schema} CASCADE;")
        admin.close()


@pytest.fixture(scope="module")
def migrated(db):
    report = migrate(db)
    assert "0001_init.sql" in report["applied"]
    return report


def _fake_parse(blocks):
    def parse(path, source_format):
        return ParsedDocument(n_pages=3, blocks=blocks, tables=[],
                              stats={"parser": "fake", "parser_version": "0"})
    return parse


ACME = DocMeta("ACME_2022_10K", "Acme Corp", "ACME", "10-K", 2022, "FY", "2022-12-31", "pdf",
               aliases=("Acme",))
GLBX = DocMeta("GLBX_2022_10K", "Globex Inc", "GLBX", "10-K", 2022, "FY", "2022-12-31", "pdf")

ACME_BLOCKS = [
    Block("text", "Item 1. Business", "Item 1. Business", 1),
    Block("text", "Acme sells anvils and rocket skates to coyotes. It's a \"niche\" market; margins\\costs vary.",
          "Item 1. Business", 1),
    Block("table", "(In millions)\n|  | 2022 | 2021 |\n|---|---|---|\n| Revenue | $12,500 | $11,600 |",
          "Item 8. Financial Statements", 2, meta={"unit": "millions", "numeric": True}),
    Block("text", "See accompanying notes.", "Item 8. Financial Statements", 3),
]


def test_parameters_round_trip_through_either_backend(db):
    row = db.query(
        "SELECT %(a)s::int + 1 AS x, %(t)s::text AS t, %(n)s::text AS n, %(arr)s::int[] AS arr, "
        "%(j)s::jsonb AS j, %(b)s::boolean AS b",
        {"a": 41, "t": "it's a \"test\" \\ ; -- $1 :'x'\nline2", "n": None, "arr": [1, 2, 3],
         "j": {"k": "v'\"x"}, "b": True})[0]
    assert row == {"x": 42, "t": "it's a \"test\" \\ ; -- $1 :'x'\nline2", "n": None, "arr": [1, 2, 3],
                   "j": {"k": "v'\"x"}, "b": True}


def test_errors_surface(db):
    with pytest.raises((DatabaseError, Exception)):
        db.query("SELECT * FROM no_such_table_anywhere")


def test_migrations_apply_once(db, migrated):
    again = migrate(db)
    assert again["applied"] == []
    assert "0001_init.sql" in again["already"]


def test_ingest_is_idempotent_and_versioned(db, migrated, tmp_path, monkeypatch):
    f = tmp_path / "acme.pdf"
    f.write_bytes(b"acme filing, first version")
    monkeypatch.setattr(pipeline, "_parse", _fake_parse(ACME_BLOCKS))

    first = ingest_document(db, f, ACME)
    assert first.status == "ingested" and first.n_chunks == 3      # heading+prose, table, trailing prose
    counts = db.query("SELECT (SELECT count(*) FROM documents) AS d, (SELECT count(*) FROM chunks) AS c")[0]

    second = ingest_document(db, f, ACME)
    assert second.status == "skipped_duplicate"
    assert db.query("SELECT (SELECT count(*) FROM documents) AS d, (SELECT count(*) FROM chunks) AS c")[0] == counts

    stored = db.query("SELECT text, chunk_type, meta, page_start FROM chunks ORDER BY seq")
    stored.sort(key=lambda r: r["page_start"])
    assert "It's a \"niche\" market; margins\\costs vary." in stored[0]["text"]
    assert stored[1]["chunk_type"] == "table" and stored[1]["meta"]["unit"] == "millions"

    f.write_bytes(b"acme filing, amended")                           # same report, new content
    third = ingest_document(db, f, ACME)
    assert third.status == "ingested"
    doc = db.query("SELECT version, status FROM documents WHERE doc_key = 'ACME_2022_10K'")[0]
    assert doc == {"version": 2, "status": "ready"}
    assert db.query("SELECT count(*) AS d FROM documents")[0]["d"] == counts["d"]
    assert db.query("SELECT count(*) AS c FROM chunks")[0]["c"] == counts["c"]


def test_failed_parse_is_recorded_and_can_be_retried(db, migrated, tmp_path, monkeypatch):
    f = tmp_path / "globex.pdf"
    f.write_bytes(b"globex filing")

    def boom(path, source_format):
        raise ValueError("encrypted PDF")
    monkeypatch.setattr(pipeline, "_parse", boom)
    res = ingest_document(db, f, GLBX)
    assert res.status == "failed" and "encrypted PDF" in res.error
    row = db.query("SELECT status, error FROM documents WHERE doc_key = 'GLBX_2022_10K'")[0]
    assert row["status"] == "failed" and "encrypted PDF" in row["error"]

    monkeypatch.setattr(pipeline, "_parse", _fake_parse([
        Block("text", "Globex employed approximately 4,200 full-time employees.", "Item 1. Business", 1)]))
    res = ingest_document(db, f, GLBX)
    assert res.status == "ingested" and res.n_chunks == 1
    assert db.query("SELECT status FROM documents WHERE doc_key = 'GLBX_2022_10K'")[0]["status"] == "ready"


def test_keyword_search_ranks_and_filters(db, migrated):
    companies = load_companies(db)
    assert {c.ticker for c in companies} == {"ACME", "GLBX"}
    hits = keyword_search(db, "How many employees does the company have?", k=5)
    assert hits and hits[0].doc_key == "GLBX_2022_10K" and hits[0].page_start == 1
    only_acme = keyword_search(db, "employees revenue anvils", k=5, filters=QueryFilters(tickers=["ACME"]))
    assert only_acme and {h.ticker for h in only_acme} == {"ACME"}
    assert keyword_search(db, "revenue", k=5, filters=QueryFilters(tickers=["ACME"], fiscal_years=[2019])) == []
    assert keyword_search(db, "the of and", k=5) == []                 # only stop words: no query
    assert keyword_search(db, "O'Brien's \"quoted\" | & ! (text)", k=5) == []
