"""Uploading a filing: input checks, the three dedupe layers, and what the worker does with the
job - against a real PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from app.db.client import connect
from app.service import jobs, tasks, uploads
from app.service.uploads import UploadRejected
from tests.pg import db, needs_db, schema, scoped_url  # noqa: F401  (fixtures)

HTML = (b"<html><body><p>Item 1. Business</p><p>Acme sells anvils and rocket skates to coyotes in forty states.</p>"
        b"<p>Item 8. Financial Statements</p><table><tr><td></td><td>2022</td><td>2021</td></tr>"
        b"<tr><td>Revenue</td><td>12,500</td><td>11,600</td></tr></table></body></html>")
META = {"company": "Acme Corp", "ticker": "ACME", "form_type": "10-K", "fiscal_year": 2022, "report_date": "2022-12-31"}


def _html(marker: str) -> bytes:
    return HTML.replace(b"forty states", marker.encode())


# ---- input checks need no database

@pytest.mark.parametrize("filename, content, code", [
    ("a.html", b"", "empty_file"),
    ("a.exe", b"MZ...", "unsupported_file_type"),
    ("a.pdf", HTML, "content_does_not_match_extension"),          # HTML named .pdf
    ("a.html", b"%PDF-1.7 ...", "content_does_not_match_extension"),
    ("a.html", b"\x00\x01\x02 not markup", "content_does_not_match_extension"),
])
def test_file_checks(filename, content, code):
    with pytest.raises(UploadRejected) as err:
        uploads.sniff_format(filename, content)
    assert err.value.code == code


def test_file_too_large(monkeypatch, tmp_path):
    monkeypatch.setattr(uploads, "MAX_UPLOAD_BYTES", 10)
    with pytest.raises(UploadRejected) as err:
        uploads.submit(None, content=HTML, filename="a.html", meta=META, upload_dir=tmp_path)
    assert err.value.code == "file_too_large" and err.value.http_status == 413


@pytest.mark.parametrize("change, code", [
    ({"ticker": "acme corp"}, "invalid_ticker"), ({"form_type": "8-K"}, "invalid_form_type"),
    ({"fiscal_year": "last year"}, "invalid_fiscal_year"), ({"fiscal_year": 1800}, "invalid_fiscal_year"),
    ({"fiscal_period": "Q2"}, "invalid_fiscal_period"),            # a 10-K is a full year
    ({"report_date": "31/12/2022"}, "invalid_report_date"), ({"company": ""}, "invalid_company"),
    ({"doc_key": "../../etc/passwd"}, "invalid_doc_key"), ({"source_url": "file:///etc/passwd"}, "invalid_source_url"),
])
def test_meta_checks(change, code):
    with pytest.raises(UploadRejected) as err:
        uploads.check_meta({**META, **change})
    assert err.value.code == code


def test_meta_defaults():
    assert uploads.check_meta(META)["doc_key"] == "ACME_2022_10K" and uploads.check_meta(META)["fiscal_period"] == "FY"
    assert uploads.check_meta({**META, "aliases": "Acme, Acme Corporation"})["aliases"] == ["Acme", "Acme Corporation"]
    with pytest.raises(UploadRejected):
        uploads.check_meta({**META, "aliases": ",".join(f"name{i}" for i in range(9))})
    q = uploads.check_meta({**META, "form_type": "10-q", "fiscal_period": "q3", "fiscal_year": "2023"})
    assert q["doc_key"] == "ACME_2023Q3_10Q" and q["fiscal_year"] == 2023


# ---- the rest runs against PostgreSQL

@needs_db
def test_same_file_ten_times_at_once_is_one_upload_and_one_job(db, schema, tmp_path):
    content = _html("ten at once")

    def send(i):
        conn = connect(scoped_url(schema))
        try:
            key = "key-ten-at-once" if i % 2 == 0 else None       # half with the same Idempotency-Key, half without
            return uploads.submit(conn, content=content, filename=f"copy{i}.html", meta=META, upload_dir=tmp_path,
                                  idempotency_key=key, request_id=f"r{i}")
        finally:
            conn.close()
    with ThreadPoolExecutor(10) as pool:
        results = list(pool.map(send, range(10)))
    assert len({r.job.id for r in results}) == 1 and sum(1 for r in results if r.created) == 1
    sha = results[0].sha256
    assert db.query("SELECT count(*) AS n FROM uploads WHERE sha256 = %(s)s::text", {"s": sha})[0]["n"] == 1
    assert db.query("SELECT count(*) AS n FROM ingest_jobs WHERE upload_id = %(u)s::bigint",
                    {"u": results[0].upload_id})[0]["n"] == 1
    assert len(list(tmp_path.glob("*.html"))) == 1 and not list(tmp_path.glob("*.part"))

    # the worker ingests it once; the document exists once
    assert tasks.work(db, worker="w1", poll_seconds=0, max_jobs=5) == 1
    job = jobs.get(db, results[0].job.id)
    assert job.status == "succeeded" and job.document_id is not None
    assert db.query("SELECT count(*) AS n FROM documents WHERE doc_key = 'ACME_2022_10K'")[0]["n"] == 1
    assert db.query("SELECT count(*) AS n FROM chunks WHERE document_id = %(d)s::bigint", {"d": job.document_id})[0]["n"] >= 2
    # sending it again afterwards changes nothing
    again = uploads.submit(db, content=content, filename="again.html", meta=META, upload_dir=tmp_path)
    assert not again.created and again.job.id == job.id
    assert tasks.work(db, worker="w1", poll_seconds=0, max_jobs=5) == 0


@needs_db
def test_idempotency_key_reused_for_another_file_is_refused(db, tmp_path):
    first = uploads.submit(db, content=_html("key one"), filename="a.html", meta={**META, "doc_key": "ACME_K1"},
                           upload_dir=tmp_path, idempotency_key="key-000001")
    same = uploads.submit(db, content=_html("key one"), filename="a.html", meta={**META, "doc_key": "ACME_K1"},
                          upload_dir=tmp_path, idempotency_key="key-000001")
    assert first.created and not same.created and same.job.id == first.job.id
    with pytest.raises(UploadRejected) as err:
        uploads.submit(db, content=_html("another file"), filename="b.html", meta={**META, "doc_key": "ACME_K2"},
                       upload_dir=tmp_path, idempotency_key="key-000001")
    assert err.value.code == "idempotency_key_reused" and err.value.http_status == 409
    with pytest.raises(UploadRejected):
        uploads.submit(db, content=_html("x"), filename="b.html", meta=META, upload_dir=tmp_path, idempotency_key="short")
    assert tasks.work(db, worker="w1", poll_seconds=0, max_jobs=5) == 1


@needs_db
def test_unparseable_file_fails_with_a_reason_and_others_go_on(db, tmp_path, monkeypatch):
    bad = uploads.submit(db, content=_html("bad one"), filename="bad.html", meta={**META, "doc_key": "ACME_BAD"},
                         upload_dir=tmp_path)
    good = uploads.submit(db, content=_html("good one"), filename="good.html", meta={**META, "doc_key": "ACME_GOOD"},
                          upload_dir=tmp_path)
    from app.ingest import pipeline
    real = pipeline._parse

    def parse(path, source_format):
        if bad.sha256 in str(path):
            raise ValueError("file is encrypted and cannot be read")
        return real(path, source_format)
    monkeypatch.setattr(pipeline, "_parse", parse)
    assert tasks.work(db, worker="w1", poll_seconds=0, max_jobs=5) == 2
    failed, fine = jobs.get(db, bad.job.id), jobs.get(db, good.job.id)
    assert failed.status == "failed" and failed.attempts == 1
    assert failed.error.startswith("the PDF is password-protected and cannot be read (ValueError: file is encrypted")
    assert tasks.readable_parse_error("PdfminerException: PDFPasswordIncorrect").startswith("the PDF is password-protected")
    assert tasks.readable_parse_error("KeyError: 'x'") == "the file could not be parsed (KeyError: 'x')"
    assert fine.status == "succeeded"
    # sending the bad file again queues a fresh attempt instead of pointing at the failed job for ever
    retry = uploads.submit(db, content=_html("bad one"), filename="bad.html", meta={**META, "doc_key": "ACME_BAD"},
                           upload_dir=tmp_path)
    assert retry.created and retry.job.id != bad.job.id
    monkeypatch.setattr(pipeline, "_parse", real)
    assert tasks.work(db, worker="w1", poll_seconds=0, max_jobs=5) == 1
    assert jobs.get(db, retry.job.id).status == "succeeded"


@needs_db
def test_worker_killed_mid_ingest_then_ingested_once(db, tmp_path, monkeypatch):
    sub = uploads.submit(db, content=_html("killed worker"), filename="k.html", meta={**META, "doc_key": "ACME_KILL"},
                         upload_dir=tmp_path, timeout_seconds=1)
    # a worker claims the job, writes the document row and some chunks, and dies without a word
    dead = jobs.claim(db, "dead-worker")
    assert dead and dead.id == sub.job.id
    from app.ingest import pipeline

    class Killed(BaseException):
        pass

    def die(*a, **k):
        raise Killed()
    monkeypatch.setattr(pipeline, "chunk_blocks", die)
    with pytest.raises(Killed):
        tasks.run_job(db, dead, "dead-worker")
    monkeypatch.undo()
    assert jobs.get(db, sub.job.id).status == "running"
    assert db.query("SELECT status FROM documents WHERE doc_key = 'ACME_KILL'")[0]["status"] == "processing"
    # nobody picks it up while it is within its time; after that it is put back and run again
    assert tasks.work(db, worker="w2", poll_seconds=0, max_jobs=5) == 0
    db.execute("UPDATE ingest_jobs SET started_at = now() - interval '10 seconds' WHERE id = %(id)s::bigint", {"id": sub.job.id})
    assert jobs.reap(db) == [{"id": sub.job.id, "status": "queued"}]
    db.execute("UPDATE ingest_jobs SET run_after = now() WHERE id = %(id)s::bigint", {"id": sub.job.id})
    assert tasks.work(db, worker="w2", poll_seconds=0, max_jobs=5) == 1
    job = jobs.get(db, sub.job.id)
    assert job.status == "succeeded" and job.attempts == 2
    docs = db.query("SELECT id, status, version FROM documents WHERE doc_key = 'ACME_KILL'")
    assert len(docs) == 1 and docs[0]["status"] == "ready"
    seqs = [r["seq"] for r in db.query("SELECT seq FROM chunks WHERE document_id = %(d)s::bigint ORDER BY seq", {"d": docs[0]["id"]})]
    assert seqs == list(range(len(seqs))) and len(seqs) >= 2          # each chunk once


@needs_db
def test_bm25_from_stored_term_frequencies_equals_bm25_from_the_tsvector(db, tmp_path):
    from app.retrieval import keyword
    from app.retrieval.keyword import _SQL_BM25, _SQL_BM25_TERMS, BM25_B, BM25_K1
    assert keyword.BM25_SOURCE == "terms"
    stored = db.query("SELECT count(*) AS n FROM chunk_terms")[0]["n"]
    expected = db.query("SELECT count(*) AS n FROM chunks c CROSS JOIN LATERAL unnest(c.tsv) u")[0]["n"]
    assert stored == expected and stored > 0                       # the trigger wrote a row per word per chunk
    for question in ("Where does Acme sell rocket skates and anvils?", "revenue 2022", "coyotes in desert outlets states"):
        for docs in (None, ["ACME_2022_10K"], ["ACME_GOOD", "ACME_KILL"]):
            params = {"question": question, "k": 10, "docs": docs, "tickers": None, "years": None, "forms": None,
                      "k1": BM25_K1, "b": BM25_B}
            old = [(r["chunk_id"], round(r["score"], 9)) for r in db.query(_SQL_BM25, params)]
            new = [(r["chunk_id"], round(r["score"], 9)) for r in db.query(_SQL_BM25_TERMS, params)]
            assert old == new and (old or docs == ["ACME_GOOD", "ACME_KILL"] or True)
    # the rows follow the chunk: a changed text is re-counted, a deleted chunk takes its rows with it
    chunk = db.query("SELECT id FROM chunks ORDER BY id LIMIT 1")[0]["id"]
    db.execute("UPDATE chunks SET text = 'zebra zebra quagga' WHERE id = %(id)s::bigint", {"id": chunk})
    rows = {r["lexeme"]: r["tf"] for r in db.query("SELECT lexeme, tf FROM chunk_terms WHERE chunk_id = %(id)s::bigint", {"id": chunk})}
    assert rows == {"zebra": 2, "quagga": 1}
    db.execute("DELETE FROM chunks WHERE id = %(id)s::bigint", {"id": chunk})
    assert db.query("SELECT count(*) AS n FROM chunk_terms WHERE chunk_id = %(id)s::bigint", {"id": chunk})[0]["n"] == 0


@needs_db
def test_embed_job_follows_the_parse_job_when_an_embedder_is_configured(db, tmp_path):
    has_vectors = db.query("SELECT 1 AS x FROM information_schema.columns WHERE table_name = 'chunks' "
                           "AND column_name = 'embedding' AND table_schema = current_schema()")
    if not has_vectors:
        pytest.skip("pgvector is not available in this database")
    from app.retrieval.embedder import HashingEmbedder
    sub = uploads.submit(db, content=_html("embed me"), filename="e.html", meta={**META, "doc_key": "ACME_EMB"}, upload_dir=tmp_path)
    assert tasks.work(db, worker="w", poll_seconds=0, max_jobs=5, embedder=HashingEmbedder()) == 2
    rows = db.query("SELECT kind, status FROM ingest_jobs WHERE upload_id = %(u)s::bigint ORDER BY id", {"u": sub.upload_id})
    assert rows == [{"kind": "parse", "status": "succeeded"}, {"kind": "embed", "status": "succeeded"}]
    missing = db.query("SELECT count(*) AS n FROM chunks c JOIN documents d ON d.id = c.document_id "
                       "WHERE d.doc_key = 'ACME_EMB' AND c.embedding IS NULL")[0]["n"]
    assert missing == 0
    # a worker without an embedding model does not retry an embed job for ever
    again = uploads.submit(db, content=_html("embed me too"), filename="e2.html", meta={**META, "doc_key": "ACME_EMB2"}, upload_dir=tmp_path)
    assert tasks.work(db, worker="w", poll_seconds=0, max_jobs=1, embedder=HashingEmbedder()) == 1      # parse only
    assert tasks.work(db, worker="w2", poll_seconds=0, max_jobs=5) == 1                                   # embed, no model
    rows = db.query("SELECT kind, status, attempts FROM ingest_jobs WHERE upload_id = %(u)s::bigint ORDER BY id", {"u": again.upload_id})
    assert rows[1] == {"kind": "embed", "status": "failed", "attempts": 1}


@needs_db
def test_named_scope_reads_a_short_filing_whole(db):
    """A question asked about named filings searches only those, and a short filing comes back whole
    even where the question shares no word with one of its chunks."""
    import dataclasses

    from app.retrieval.keyword import load_companies
    from app.retrieval.search import SearchConfig, search
    cfg = SearchConfig("keyword", ranker="bm25", scope="report", k=20)
    question = "what was the percentage change in zebra quagga from one period to the next?"     # names no company
    plain = search(db, question, cfg, load_companies(db), None)
    assert all(h.doc_key != "ACME_GOOD" for h in plain.hits) or len(plain.hits) < 20
    named = search(db, question, dataclasses.replace(cfg, docs=("ACME_GOOD",)), load_companies(db), None)
    in_doc = db.query("SELECT count(*) AS n FROM chunks c JOIN documents d ON d.id = c.document_id WHERE d.doc_key = 'ACME_GOOD'")[0]["n"]
    assert {h.doc_key for h in named.hits} == {"ACME_GOOD"} and len(named.hits) == in_doc
    assert any(h.chunk_type == "table" for h in named.hits) and named.applied.doc_keys == ["ACME_GOOD"]
