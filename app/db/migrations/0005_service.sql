-- V4: the service layer.  Uploads, a job queue kept in PostgreSQL, and what an answer needs to be
-- served again (request id, cache key, error).
--
-- The queue is `ingest_jobs` itself.  A job is claimed with one UPDATE ... FOR UPDATE SKIP LOCKED
-- statement, so two workers never take the same job; a job that fails is put back with a later
-- `run_after` until `max_attempts` is used up; a job that runs longer than `timeout_seconds` is
-- taken to belong to a dead worker and is put back the same way (app/service/jobs.py).

CREATE TABLE uploads (
    id             bigserial PRIMARY KEY,
    sha256         char(64) NOT NULL UNIQUE,          -- the same bytes are stored and queued once
    filename       text NOT NULL,
    source_format  text NOT NULL CHECK (source_format IN ('pdf', 'html')),
    size_bytes     bigint NOT NULL,
    stored_path    text NOT NULL,
    meta           jsonb NOT NULL,                    -- what the uploader said the file is (DocMeta)
    document_id    bigint REFERENCES documents(id) ON DELETE SET NULL,
    created_at     timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE ingest_jobs
    ADD COLUMN kind             text NOT NULL DEFAULT 'parse' CHECK (kind IN ('parse', 'embed')),
    ADD COLUMN upload_id        bigint REFERENCES uploads(id) ON DELETE CASCADE,
    ADD COLUMN payload          jsonb NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN max_attempts     integer NOT NULL DEFAULT 3,
    ADD COLUMN timeout_seconds  integer NOT NULL DEFAULT 600,
    ADD COLUMN run_after        timestamptz NOT NULL DEFAULT now(),
    ADD COLUMN started_at       timestamptz,
    ADD COLUMN locked_by        text,
    ADD COLUMN request_id       text;

-- queueing lock: at most one job of a kind waiting or running per upload
CREATE UNIQUE INDEX ingest_jobs_one_pending ON ingest_jobs (upload_id, kind)
    WHERE status IN ('queued', 'running');
CREATE INDEX ingest_jobs_ready_idx ON ingest_jobs (run_after, id) WHERE status = 'queued';

ALTER TABLE answers
    ADD COLUMN request_id      text,
    ADD COLUMN cache_key       char(64),
    ADD COLUMN served_from     bigint REFERENCES answers(id) ON DELETE SET NULL,   -- a cache hit points at the answer it repeats
    ADD COLUMN error           text,
    ADD COLUMN corpus_version  text;
CREATE INDEX answers_cache_idx ON answers (cache_key, id DESC) WHERE served_from IS NULL;
