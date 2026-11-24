"""The job queue, kept in the `ingest_jobs` table.

Every operation is a single SQL statement, so it is atomic without an explicit transaction and
behaves the same with both database backends.

- enqueue: at most one job of a kind may be queued or running for an upload (a partial unique
  index, the "queueing lock"); a second enqueue returns the job that is already there.
- claim:   one UPDATE whose subquery selects FOR UPDATE SKIP LOCKED, so concurrent workers each get
           a different job or none.
- fail:    a retryable failure puts the job back with `run_after` pushed out exponentially until
           `max_attempts` is used up; then, or when the failure cannot be retried, it is failed for
           good with the reason kept in `error`.
- reap:    a job that has been running longer than its `timeout_seconds` belongs to a worker that
           died or hung; it is put back (or failed) exactly like a retryable failure.
- finish:  succeed / fail only count when the job is still running under the same worker, so a
           worker that comes back after its job was reaped cannot overwrite the newer attempt.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.db.client import Database

BACKOFF_BASE_SECONDS = 2.0      # delay before the second attempt; doubles after each further failure
BACKOFF_MAX_SECONDS = 60.0

_COLUMNS = ("id, kind, status, upload_id, document_id, attempts, max_attempts, timeout_seconds, payload, error, "
            "idempotency_key, request_id, locked_by, created_at, started_at, finished_at, run_after")


@dataclass(frozen=True)
class Job:
    id: int
    kind: str
    status: str
    upload_id: int | None
    document_id: int | None
    attempts: int
    max_attempts: int
    timeout_seconds: int
    payload: dict[str, Any]
    error: str | None
    idempotency_key: str | None
    request_id: str | None
    locked_by: str | None
    created_at: Any = None
    started_at: Any = None
    finished_at: Any = None
    run_after: Any = None

    def public(self) -> dict[str, Any]:
        """What GET /v1/jobs/{id} returns."""
        return {"id": self.id, "kind": self.kind, "status": self.status, "attempts": self.attempts,
                "max_attempts": self.max_attempts, "error": self.error, "document_id": self.document_id,
                "created_at": _iso(self.created_at), "started_at": _iso(self.started_at),
                "finished_at": _iso(self.finished_at)}


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _job(row: dict[str, Any]) -> Job:
    payload = row.get("payload") or {}
    if isinstance(payload, str):
        import json
        payload = json.loads(payload)
    return Job(**{**row, "payload": payload})


def backoff_seconds(attempts: int) -> float:
    """Delay before the next attempt, after `attempts` have been made."""
    return min(BACKOFF_BASE_SECONDS * (2 ** max(attempts - 1, 0)), BACKOFF_MAX_SECONDS)


def get(db: Database, job_id: int) -> Job | None:
    rows = db.query(f"SELECT {_COLUMNS} FROM ingest_jobs WHERE id = %(id)s::bigint", {"id": job_id})
    return _job(rows[0]) if rows else None


def enqueue(db: Database, *, upload_id: int, kind: str = "parse", document_id: int | None = None,
            payload: dict[str, Any] | None = None, request_id: str | None = None, max_attempts: int = 3,
            timeout_seconds: int = 600) -> tuple[Job, bool]:
    """Queue a job unless one of this kind is already queued or running for the upload.
    Returns the job and whether it was created by this call."""
    rows = db.query(
        "INSERT INTO ingest_jobs (upload_id, kind, document_id, payload, request_id, max_attempts, timeout_seconds) "
        "VALUES (%(upload)s::bigint, %(kind)s::text, %(doc)s::bigint, %(payload)s::jsonb, %(rid)s::text, "
        "%(max)s::int, %(timeout)s::int) "
        "ON CONFLICT (upload_id, kind) WHERE status IN ('queued', 'running') DO NOTHING "
        f"RETURNING {_COLUMNS}",
        {"upload": upload_id, "kind": kind, "doc": document_id, "payload": payload or {}, "rid": request_id,
         "max": max_attempts, "timeout": timeout_seconds})
    if rows:
        return _job(rows[0]), True
    pending = db.query(
        f"SELECT {_COLUMNS} FROM ingest_jobs WHERE upload_id = %(upload)s::bigint AND kind = %(kind)s::text "
        "ORDER BY (status IN ('queued', 'running')) DESC, id DESC LIMIT 1", {"upload": upload_id, "kind": kind})
    return _job(pending[0]), False


def claim(db: Database, worker: str) -> Job | None:
    rows = db.query(
        "UPDATE ingest_jobs SET status = 'running', attempts = attempts + 1, started_at = now(), "
        "locked_by = %(worker)s::text, error = NULL "
        "WHERE id = (SELECT id FROM ingest_jobs WHERE status = 'queued' AND run_after <= now() "
        "            ORDER BY run_after, id FOR UPDATE SKIP LOCKED LIMIT 1) "
        f"RETURNING {_COLUMNS}", {"worker": worker})
    return _job(rows[0]) if rows else None


def succeed(db: Database, job_id: int, worker: str, *, document_id: int | None = None) -> bool:
    rows = db.query(
        "UPDATE ingest_jobs SET status = 'succeeded', finished_at = now(), "
        "document_id = COALESCE(%(doc)s::bigint, document_id) "
        "WHERE id = %(id)s::bigint AND status = 'running' AND locked_by = %(worker)s::text RETURNING id",
        {"id": job_id, "worker": worker, "doc": document_id})
    return bool(rows)


_PUT_BACK = (
    "status = CASE WHEN {retry} AND attempts < max_attempts THEN 'queued' ELSE 'failed' END, "
    "finished_at = CASE WHEN {retry} AND attempts < max_attempts THEN NULL ELSE now() END, "
    "run_after = CASE WHEN {retry} AND attempts < max_attempts "
    "            THEN now() + make_interval(secs => LEAST(%(base)s::float8 * power(2, attempts - 1), %(cap)s::float8)) "
    "            ELSE run_after END, "
    "error = %(error)s::text, locked_by = NULL")


def fail(db: Database, job_id: int, worker: str, error: str, *, retryable: bool = True) -> str | None:
    """Record a failed attempt.  Returns the job's new status ('queued' when it will be tried
    again, 'failed' when not), or None when the job was no longer this worker's."""
    rows = db.query(
        "UPDATE ingest_jobs SET " + _PUT_BACK.format(retry="%(retry)s::boolean") +
        " WHERE id = %(id)s::bigint AND status = 'running' AND locked_by = %(worker)s::text RETURNING status",
        {"id": job_id, "worker": worker, "error": error[:2000], "retry": retryable,
         "base": BACKOFF_BASE_SECONDS, "cap": BACKOFF_MAX_SECONDS})
    return rows[0]["status"] if rows else None


def reap(db: Database) -> list[dict[str, Any]]:
    """Put back (or fail) jobs that ran past their timeout.  Returns [{id, status}]."""
    return db.query(
        "UPDATE ingest_jobs SET " + _PUT_BACK.format(retry="true") +
        " WHERE status = 'running' AND started_at + make_interval(secs => timeout_seconds) < now() "
        "RETURNING id, status",
        {"error": "timed out: no result within the job's time limit (worker stopped or hung)",
         "base": BACKOFF_BASE_SECONDS, "cap": BACKOFF_MAX_SECONDS})


def release(db: Database, worker: str, reason: str) -> list[dict[str, Any]]:
    """Put back the jobs this worker holds (it lost its database connection mid-job and has just
    reconnected: nobody is working on them, so they need not wait for their timeout)."""
    return db.query(
        "UPDATE ingest_jobs SET " + _PUT_BACK.format(retry="true") +
        " WHERE status = 'running' AND locked_by = %(worker)s::text RETURNING id, status",
        {"worker": worker, "error": reason[:2000], "base": BACKOFF_BASE_SECONDS, "cap": BACKOFF_MAX_SECONDS})


def counts(db: Database) -> dict[str, int]:
    rows = db.query("SELECT status, count(*) AS n FROM ingest_jobs GROUP BY status")
    return {r["status"]: int(r["n"]) for r in rows}
