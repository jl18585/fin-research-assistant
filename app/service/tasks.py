"""What a worker does with a claimed job."""

from __future__ import annotations

import os
import socket
import time
import uuid
from typing import Any, Callable

from app.db.client import Database
from app.ingest.pipeline import DocMeta, ingest_document
from app.retrieval.embedder import Embedder
from app.retrieval.vector import embed_missing
from app.service import jobs
from app.service.jobs import Job
from app.service.log import bind, log


class ConnectionLost(RuntimeError):
    """The worker's database connection stopped working; the caller should open a new one."""


_CACHE: list[Any] = []


def _embedding_cache() -> Any:
    """Vectors computed by earlier runs (FRA_EMBED_CACHE, a file written by EmbeddingCache), read once
    per process.  Optional: without it every chunk is embedded here."""
    if not _CACHE:
        path = os.environ.get("FRA_EMBED_CACHE", "")
        cache = None
        if path and os.path.exists(path):
            from app.retrieval.vector import EmbeddingCache
            cache = EmbeddingCache(path)
        _CACHE.append(cache)
    return _CACHE[0]


def readable_parse_error(error: str | None) -> str:
    """The parser's exception, with a plain sentence in front for the cases a user can act on."""
    detail = error or "no detail"
    low = detail.casefold()
    if "password" in low or "encrypt" in low:
        return f"the PDF is password-protected and cannot be read ({detail})"
    if "no /root" in low or "eof" in low or "not a pdf" in low or "syntax" in low:
        return f"the file is damaged or is not a complete PDF ({detail})"
    return f"the file could not be parsed ({detail})"


def worker_name() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"


def _upload(db: Database, upload_id: int | None) -> dict[str, Any]:
    rows = db.query("SELECT id, stored_path, source_format, meta, document_id FROM uploads WHERE id = %(id)s::bigint",
                    {"id": upload_id})
    if not rows:
        raise LookupError(f"upload {upload_id} does not exist")
    row = rows[0]
    if isinstance(row["meta"], str):
        import json
        row["meta"] = json.loads(row["meta"])
    return row


def run_job(db: Database, job: Job, worker: str, *, embedder: Embedder | None = None) -> str:
    """Run one claimed job to an end state.  Returns the job's status afterwards: 'succeeded',
    'queued' (will be retried), 'failed', or 'lost' (it was reaped and is someone else's now)."""
    with bind(request_id=job.request_id, job_id=job.id):
        t0 = time.perf_counter()
        try:
            if job.kind == "parse":
                up = _upload(db, job.upload_id)
                if not os.path.exists(up["stored_path"]):
                    status = jobs.fail(db, job.id, worker, "the uploaded file is no longer on disk", retryable=False)
                else:
                    fields = dict(up["meta"])
                    fields["aliases"] = tuple(fields.get("aliases") or ())
                    res = ingest_document(db, up["stored_path"], DocMeta(source_format=up["source_format"], **fields))
                    if res.status == "failed":
                        # the file was read and could not be parsed: trying again cannot change that
                        status = jobs.fail(db, job.id, worker, readable_parse_error(res.error), retryable=False)
                    else:
                        db.execute("UPDATE uploads SET document_id = %(d)s::bigint WHERE id = %(u)s::bigint",
                                   {"d": res.document_id, "u": up["id"]})
                        if embedder is not None:
                            jobs.enqueue(db, upload_id=up["id"], kind="embed", document_id=res.document_id,
                                         request_id=job.request_id, timeout_seconds=max(job.timeout_seconds, 1800))
                        status = "succeeded" if jobs.succeed(db, job.id, worker, document_id=res.document_id) else None
            elif job.kind == "embed":
                if embedder is None:
                    status = jobs.fail(db, job.id, worker, "no embedding model is configured for this worker", retryable=False)
                else:
                    cache = _embedding_cache()
                    embed_missing(db, embedder, cache=cache)
                    if cache is not None:
                        log("embedding_cache", hits=cache.hits, misses=cache.misses)
                    status = "succeeded" if jobs.succeed(db, job.id, worker) else None
            else:
                status = jobs.fail(db, job.id, worker, f"unknown job kind {job.kind!r}", retryable=False)
        except Exception as exc:                      # the database went away, the disk filled up, ...: try again later
            try:
                status = jobs.fail(db, job.id, worker, f"{type(exc).__name__}: {exc}", retryable=True)
            except Exception:                         # cannot even record it; the reaper will put the job back
                status = "running"
        status = status or "lost"
        log("job_finished", kind=job.kind, status=status, attempt=job.attempts,
            ms=int((time.perf_counter() - t0) * 1000))
        return status


def work(db: Database, *, embedder: Embedder | None = None, worker: str | None = None, poll_seconds: float = 1.0,
         stop: Callable[[], bool] = lambda: False, max_jobs: int | None = None,
         sleep: Callable[[float], None] = time.sleep, reconnect_on_error: bool = False) -> int:
    """Claim and run jobs until `stop()` is true (or `max_jobs` are done).  Returns jobs run.

    reconnect_on_error: a failed queue query raises ConnectionLost instead of being retried on the
    same connection (a dropped psycopg connection does not come back by itself)."""
    worker = worker or worker_name()
    done = 0
    log("worker_started", worker=worker, embedder=getattr(embedder, "name", None))
    while not stop() and (max_jobs is None or done < max_jobs):
        try:
            for reaped in jobs.reap(db):
                log("job_reaped", job_id=reaped["id"], status=reaped["status"])
            job = jobs.claim(db, worker)
        except Exception as exc:                      # database not reachable: wait and try again
            log("worker_database_error", error=f"{type(exc).__name__}: {exc}"[:300])
            if reconnect_on_error:
                raise ConnectionLost(f"{type(exc).__name__}: {exc}") from exc
            sleep(poll_seconds)
            continue
        if job is None:
            if max_jobs is not None and poll_seconds == 0:
                break
            sleep(poll_seconds)
            continue
        run_job(db, job, worker, embedder=embedder)
        done += 1
    return done
