"""The job queue against a real PostgreSQL: queueing lock, claiming, retry with backoff, timeout."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from app.db.client import connect
from app.service import jobs
from tests.pg import db, needs_db, schema, scoped_url  # noqa: F401  (fixtures)

pytestmark = needs_db


def _upload(db, n: int) -> int:
    return db.query(
        "INSERT INTO uploads (sha256, filename, source_format, size_bytes, stored_path, meta) "
        "VALUES (%(sha)s::text, 'f.html', 'html', 10, '/tmp/f', '{}'::jsonb) RETURNING id",
        {"sha": f"{n:064x}"})[0]["id"]


def test_backoff_doubles_and_is_capped():
    assert [jobs.backoff_seconds(n) for n in (1, 2, 3, 4)] == [2.0, 4.0, 8.0, 16.0]
    assert jobs.backoff_seconds(20) == jobs.BACKOFF_MAX_SECONDS


def test_one_pending_job_per_upload_and_kind(db):
    up = _upload(db, 1)
    first, created = jobs.enqueue(db, upload_id=up, request_id="r-1")
    again, created_again = jobs.enqueue(db, upload_id=up)
    assert created and not created_again and again.id == first.id and first.status == "queued"
    other_kind, created_other = jobs.enqueue(db, upload_id=up, kind="embed")
    assert created_other and other_kind.id != first.id
    # once the job is finished the lock is free again
    mine = jobs.claim(db, "w1")
    assert mine and mine.id == first.id and mine.attempts == 1 and mine.request_id == "r-1"
    assert jobs.succeed(db, mine.id, "w1", document_id=None)
    later, created_later = jobs.enqueue(db, upload_id=up)
    assert created_later and later.id != first.id
    for j in (other_kind, later):                       # leave the queue empty for the next tests
        got = jobs.claim(db, "w1")
        assert got and jobs.succeed(db, got.id, "w1")
    assert jobs.claim(db, "w1") is None


def test_concurrent_enqueue_creates_one_job(db, schema):
    up = _upload(db, 2)

    def enqueue(_):
        conn = connect(scoped_url(schema))
        try:
            return jobs.enqueue(conn, upload_id=up)
        finally:
            conn.close()
    with ThreadPoolExecutor(10) as pool:
        results = list(pool.map(enqueue, range(10)))
    assert sum(1 for _, created in results if created) == 1
    assert len({job.id for job, _ in results}) == 1
    got = jobs.claim(db, "w1")
    assert got and jobs.succeed(db, got.id, "w1")


def test_concurrent_workers_never_share_a_job(db, schema):
    ids = [jobs.enqueue(db, upload_id=_upload(db, 100 + i))[0].id for i in range(6)]

    def work(n):
        conn = connect(scoped_url(schema))
        try:
            job = jobs.claim(conn, f"w{n}")
            return job.id if job else None
        finally:
            conn.close()
    with ThreadPoolExecutor(12) as pool:
        claimed = [c for c in pool.map(work, range(12)) if c is not None]
    assert sorted(claimed) == sorted(ids)               # each job once, six workers got nothing
    for n, job_id in enumerate(claimed):
        job = jobs.get(db, job_id)
        assert job and jobs.succeed(db, job_id, job.locked_by)


def test_retry_with_backoff_then_failed_for_good(db):
    up = _upload(db, 3)
    job, _ = jobs.enqueue(db, upload_id=up, max_attempts=2)
    first = jobs.claim(db, "w1")
    assert first and first.id == job.id
    assert jobs.fail(db, job.id, "w1", "database connection lost") == "queued"
    waiting = jobs.get(db, job.id)
    assert waiting and waiting.status == "queued" and waiting.error == "database connection lost"
    assert jobs.claim(db, "w1") is None                 # not before run_after
    db.execute("UPDATE ingest_jobs SET run_after = now() WHERE id = %(id)s::bigint", {"id": job.id})
    second = jobs.claim(db, "w2")
    assert second and second.attempts == 2
    assert jobs.fail(db, job.id, "w2", "database connection lost") == "failed"     # attempts used up
    done = jobs.get(db, job.id)
    assert done and done.status == "failed" and done.finished_at is not None


def test_failure_that_cannot_be_retried_fails_at_once(db):
    job, _ = jobs.enqueue(db, upload_id=_upload(db, 4))
    assert jobs.claim(db, "w1")
    assert jobs.fail(db, job.id, "w1", "the PDF is encrypted", retryable=False) == "failed"
    final = jobs.get(db, job.id)
    assert final and final.attempts == 1 and final.error == "the PDF is encrypted"
    assert final.public()["status"] == "failed" and final.public()["error"] == "the PDF is encrypted"


def test_job_of_a_dead_worker_is_put_back_and_the_late_worker_cannot_finish_it(db):
    job, _ = jobs.enqueue(db, upload_id=_upload(db, 5), timeout_seconds=1)
    assert jobs.claim(db, "dead")
    assert jobs.reap(db) == []                          # still within its time
    db.execute("UPDATE ingest_jobs SET started_at = now() - interval '5 seconds' WHERE id = %(id)s::bigint", {"id": job.id})
    assert jobs.reap(db) == [{"id": job.id, "status": "queued"}]
    db.execute("UPDATE ingest_jobs SET run_after = now() WHERE id = %(id)s::bigint", {"id": job.id})
    again = jobs.claim(db, "alive")
    assert again and again.attempts == 2 and again.locked_by == "alive"
    assert jobs.succeed(db, job.id, "dead") is False    # the first worker wakes up too late
    assert jobs.fail(db, job.id, "dead", "late") is None
    assert jobs.succeed(db, job.id, "alive", document_id=None)
    assert jobs.get(db, job.id).status == "succeeded"
    assert jobs.counts(db).get("running", 0) == 0


def test_worker_that_reconnects_puts_its_own_jobs_back(db):
    mine, _ = jobs.enqueue(db, upload_id=_upload(db, 6))
    assert jobs.claim(db, "w-reconnect").id == mine.id
    other, _ = jobs.enqueue(db, upload_id=_upload(db, 7))
    assert jobs.claim(db, "w-other").id == other.id
    assert jobs.release(db, "w-reconnect", "lost the database connection") == [{"id": mine.id, "status": "queued"}]
    assert jobs.get(db, mine.id).error == "lost the database connection"
    assert jobs.get(db, other.id).status == "running"          # another worker's job is left alone
    assert jobs.succeed(db, other.id, "w-other")
    db.execute("UPDATE ingest_jobs SET run_after = now() WHERE id = %(id)s::bigint", {"id": mine.id})
    again = jobs.claim(db, "w-reconnect")
    assert again.id == mine.id and jobs.succeed(db, mine.id, "w-reconnect")
