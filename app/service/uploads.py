"""Accepting a filing: input checks, and three layers that keep one file from being stored or
queued twice (plan A6).

1. `Idempotency-Key`: a repeated request with the same key gets the job of the first one.  The
   same key with different bytes is refused.
2. The file's sha256 is unique in `uploads`: the same bytes are stored once, whoever sends them
   and with whatever key.
3. The queueing lock in `ingest_jobs` (app/service/jobs.py): one pending job per upload.

The upload row and its first job are created by one SQL statement, so a concurrent request for
the same bytes either creates both or finds both.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.db.client import Database, DatabaseError
from app.service import jobs
from app.service.jobs import Job

MAX_UPLOAD_BYTES = int(os.environ.get("FRA_MAX_UPLOAD_MB", "50")) * 1024 * 1024
FORM_TYPES = ("10-K", "10-Q")
FISCAL_PERIODS = {"10-K": ("FY",), "10-Q": ("Q1", "Q2", "Q3")}
_TICKER = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")
_DOC_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{2,79}$")
_KEY = re.compile(r"^[\x21-\x7e]{8,200}$")


class UploadRejected(ValueError):
    """The request is not acceptable as it stands.  `code` is stable; `http_status` is what the
    API answers with."""

    def __init__(self, code: str, message: str, http_status: int = 422):
        super().__init__(message)
        self.code, self.message, self.http_status = code, message, http_status


@dataclass(frozen=True)
class Submission:
    job: Job
    created: bool               # False: the file (or the key) was seen before; this is the earlier job
    upload_id: int
    sha256: str


def sniff_format(filename: str, content: bytes) -> str:
    """'pdf' or 'html', from the extension and the first bytes, which have to agree."""
    ext = Path(filename).suffix.lower().lstrip(".")
    claimed = {"pdf": "pdf", "htm": "html", "html": "html"}.get(ext)
    if claimed is None:
        raise UploadRejected("unsupported_file_type", f"only .pdf, .htm and .html files are accepted, not {ext!r}", 415)
    if not content:
        raise UploadRejected("empty_file", "the file is empty")
    head = content[:4096]
    if head.lstrip().startswith(b"%PDF-"):
        actual = "pdf"
    elif re.search(rb"<(!doctype\s+html|html|head|body|\?xml|xbrl|div|table)\b", head, re.IGNORECASE):
        actual = "html"
    else:
        actual = None
    if actual != claimed:
        raise UploadRejected("content_does_not_match_extension",
                             f"the file is named .{ext} but its content is not {claimed.upper()}", 415)
    return claimed


def check_meta(meta: dict[str, Any]) -> dict[str, Any]:
    """Validate what the uploader says the file is; returns the fields of `DocMeta`."""
    def text(name: str, limit: int) -> str:
        value = str(meta.get(name) or "").strip()
        if not value or len(value) > limit:
            raise UploadRejected("invalid_" + name, f"{name} is required and at most {limit} characters")
        return value
    ticker = text("ticker", 10).upper()
    if not _TICKER.match(ticker):
        raise UploadRejected("invalid_ticker", "ticker: letters, digits, '.' and '-' only")
    form = str(meta.get("form_type") or "").strip().upper()
    if form not in FORM_TYPES:
        raise UploadRejected("invalid_form_type", f"form_type must be one of {', '.join(FORM_TYPES)}")
    period = str(meta.get("fiscal_period") or ("FY" if form == "10-K" else "")).strip().upper()
    if period not in FISCAL_PERIODS[form]:
        raise UploadRejected("invalid_fiscal_period",
                             f"fiscal_period for a {form} must be one of {', '.join(FISCAL_PERIODS[form])}")
    try:
        year = int(meta.get("fiscal_year"))    # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise UploadRejected("invalid_fiscal_year", "fiscal_year must be a year") from None
    if not 1990 <= year <= 2100:
        raise UploadRejected("invalid_fiscal_year", "fiscal_year must be between 1990 and 2100")
    report_date = str(meta.get("report_date") or "").strip() or None
    if report_date:
        try:
            dt.date.fromisoformat(report_date)
        except ValueError:
            raise UploadRejected("invalid_report_date", "report_date must be YYYY-MM-DD") from None
    doc_key = str(meta.get("doc_key") or "").strip() or \
        f"{ticker}_{year}{'' if period == 'FY' else period}_{form.replace('-', '')}"
    if not _DOC_KEY.match(doc_key):
        raise UploadRejected("invalid_doc_key", "doc_key: letters, digits, '_', '.', '-', 3 to 80 characters")
    source_url = str(meta.get("source_url") or "").strip() or None
    if source_url and (len(source_url) > 500 or not source_url.startswith(("http://", "https://"))):
        raise UploadRejected("invalid_source_url", "source_url must be an http(s) address of at most 500 characters")
    raw_aliases = meta.get("aliases") or ()
    if isinstance(raw_aliases, str):
        raw_aliases = raw_aliases.split(",")
    aliases = [a.strip() for a in raw_aliases if str(a).strip()]
    if len(aliases) > 8 or any(len(a) > 80 or len(a) < 2 for a in aliases):
        raise UploadRejected("invalid_aliases", "aliases: at most 8 names of 2 to 80 characters, separated by commas")
    return {"doc_key": doc_key, "company": text("company", 200), "ticker": ticker, "form_type": form,
            "fiscal_year": year, "fiscal_period": period, "report_date": report_date, "source_url": source_url,
            "aliases": aliases}


def _store(upload_dir: Path, sha: str, source_format: str, content: bytes) -> Path:
    """Write the bytes under their hash.  The same bytes always land on the same path, and the
    rename is atomic, so concurrent requests cannot leave a half-written file."""
    upload_dir.mkdir(parents=True, exist_ok=True)
    final = upload_dir / f"{sha}.{source_format}"
    if not final.exists():
        fd, tmp = tempfile.mkstemp(dir=upload_dir, prefix=sha[:12] + ".", suffix=".part")
        with os.fdopen(fd, "wb") as fh:
            fh.write(content)
        os.replace(tmp, final)
    return final


def _job_for_key(db: Database, key: str) -> tuple[Job, str] | None:
    rows = db.query(
        "SELECT j.id, u.sha256 FROM ingest_jobs j JOIN uploads u ON u.id = j.upload_id "
        "WHERE j.idempotency_key = %(k)s::text", {"k": key})
    if not rows:
        return None
    job = jobs.get(db, rows[0]["id"])
    assert job is not None
    return job, str(rows[0]["sha256"]).strip()


def submit(db: Database, *, content: bytes, filename: str, meta: dict[str, Any], upload_dir: str | Path,
           idempotency_key: str | None = None, request_id: str | None = None, max_attempts: int = 3,
           timeout_seconds: int = 600) -> Submission:
    if len(content) > MAX_UPLOAD_BYTES:
        raise UploadRejected("file_too_large", f"the file is larger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB", 413)
    source_format = sniff_format(filename, content)
    fields = check_meta(meta)
    if idempotency_key is not None and not _KEY.match(idempotency_key):
        raise UploadRejected("invalid_idempotency_key", "Idempotency-Key: 8 to 200 printable ASCII characters", 400)
    sha = hashlib.sha256(content).hexdigest()

    def same_key() -> Submission | None:
        found = _job_for_key(db, idempotency_key) if idempotency_key else None
        if found is None:
            return None
        job, their_sha = found
        if their_sha != sha:
            raise UploadRejected("idempotency_key_reused",
                                 "this Idempotency-Key was used for a different file", 409)
        assert job.upload_id is not None
        return Submission(job, False, job.upload_id, sha)

    earlier = same_key()                                           # layer 1
    if earlier:
        return earlier
    path = _store(Path(upload_dir), sha, source_format, content)
    params = {"sha": sha, "filename": Path(filename).name[:200], "fmt": source_format, "size": len(content),
              "path": str(path), "meta": fields, "key": idempotency_key, "rid": request_id,
              "max": max_attempts, "timeout": timeout_seconds}
    try:
        rows = db.query(                                           # layer 2, and the first job with it
            "WITH up AS (INSERT INTO uploads (sha256, filename, source_format, size_bytes, stored_path, meta) "
            "            VALUES (%(sha)s::text, %(filename)s::text, %(fmt)s::text, %(size)s::bigint, %(path)s::text, "
            "                    %(meta)s::jsonb) ON CONFLICT (sha256) DO NOTHING RETURNING id), "
            "job AS (INSERT INTO ingest_jobs (upload_id, kind, idempotency_key, request_id, max_attempts, timeout_seconds) "
            "        SELECT id, 'parse', %(key)s::text, %(rid)s::text, %(max)s::int, %(timeout)s::int FROM up RETURNING id) "
            "SELECT (SELECT id FROM up) AS upload_id, (SELECT id FROM job) AS job_id", params)
    except DatabaseError:
        earlier = same_key()            # lost a race for the same key: the other request's job is the answer
        if earlier:
            return earlier
        raise
    if rows and rows[0]["job_id"] is not None:
        job = jobs.get(db, rows[0]["job_id"])
        assert job is not None
        return Submission(job, True, int(rows[0]["upload_id"]), sha)

    # the bytes were uploaded before
    upload = db.query("SELECT id, document_id FROM uploads WHERE sha256 = %(sha)s::text", {"sha": sha})[0]
    latest = db.query(
        "SELECT id, status FROM ingest_jobs WHERE upload_id = %(u)s::bigint AND kind = 'parse' "
        "ORDER BY (status IN ('queued', 'running')) DESC, id DESC LIMIT 1", {"u": upload["id"]})
    if latest and not (latest[0]["status"] == "failed" and upload["document_id"] is None):
        job = jobs.get(db, latest[0]["id"])
        assert job is not None
        return Submission(job, False, int(upload["id"]), sha)
    # its last attempt failed and nothing was ingested: sending the file again queues a new attempt (layer 3)
    job, created = jobs.enqueue(db, upload_id=int(upload["id"]), request_id=request_id, max_attempts=max_attempts,
                                timeout_seconds=timeout_seconds)
    return Submission(job, created, int(upload["id"]), sha)
