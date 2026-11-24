-- Schema from plan section 4.  Plain SQL so it can be applied by the built-in
-- runner today and wrapped by Alembic when the service layer is added.

CREATE TABLE companies (
    ticker        text PRIMARY KEY,
    name          text NOT NULL,
    aliases       text[] NOT NULL DEFAULT '{}',
    match_ticker  boolean NOT NULL DEFAULT true     -- false when the ticker is an ordinary word
);

CREATE TABLE documents (
    id             bigserial PRIMARY KEY,
    doc_key        text NOT NULL UNIQUE,            -- stable name, e.g. AMD_2022_10K
    company        text NOT NULL,
    ticker         text NOT NULL REFERENCES companies(ticker),
    form_type      text NOT NULL,                   -- 10-K | 10-Q
    fiscal_year    integer NOT NULL,
    fiscal_period  text NOT NULL,                   -- FY | Q1..Q4
    report_date    date,                            -- period end
    source_url     text,
    source_format  text NOT NULL,                   -- pdf | html
    sha256         char(64) NOT NULL UNIQUE,
    version        integer NOT NULL DEFAULT 1,
    status         text NOT NULL DEFAULT 'processing'
                   CHECK (status IN ('processing', 'ready', 'failed')),
    n_pages        integer,
    parser         text,
    parse_stats    jsonb NOT NULL DEFAULT '{}'::jsonb,
    error          text,
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE chunks (
    id           bigserial PRIMARY KEY,
    document_id  bigint NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    seq          integer NOT NULL,
    section      text NOT NULL DEFAULT '',
    page_start   integer,                           -- 1 = first physical page of the PDF; NULL for HTML
    page_end     integer,
    para_start   integer,
    para_end     integer,
    chunk_type   text NOT NULL CHECK (chunk_type IN ('text', 'table')),
    table_part   integer,
    text         text NOT NULL,
    n_tokens     integer NOT NULL,
    text_hash    char(64) NOT NULL,
    dup_group    integer,
    meta         jsonb NOT NULL DEFAULT '{}'::jsonb,
    tsv          tsvector GENERATED ALWAYS AS (to_tsvector('english', text)) STORED,
    UNIQUE (document_id, seq)
);
CREATE INDEX chunks_tsv_idx ON chunks USING gin (tsv);
CREATE INDEX chunks_document_idx ON chunks (document_id);

CREATE TABLE ingest_jobs (
    id               bigserial PRIMARY KEY,
    document_id      bigint REFERENCES documents(id) ON DELETE CASCADE,
    status           text NOT NULL DEFAULT 'queued'
                     CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
    attempts         integer NOT NULL DEFAULT 0,
    error            text,
    idempotency_key  text UNIQUE,
    created_at       timestamptz NOT NULL DEFAULT now(),
    finished_at      timestamptz
);

CREATE TABLE model_configs (
    id               bigserial PRIMARY KEY,
    name             text NOT NULL UNIQUE,
    llm              text,
    embedding_model  text,
    retrieval_mode   text NOT NULL,                 -- keyword | vector | hybrid
    k                integer NOT NULL,
    prompt_version   text,
    orchestration    text,                          -- fixed | agent | NULL for retrieval-only runs
    params           jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE answers (
    id               bigserial PRIMARY KEY,
    question         text NOT NULL,
    answer_json      jsonb NOT NULL,
    status           text NOT NULL CHECK (status IN ('answered', 'abstained', 'failed')),
    model_config_id  bigint REFERENCES model_configs(id),
    latency_ms       integer,
    tokens_in        integer,
    tokens_out       integer,
    cost             numeric(12, 6),
    created_at       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE citations (
    id         bigserial PRIMARY KEY,
    answer_id  bigint NOT NULL REFERENCES answers(id) ON DELETE CASCADE,
    chunk_id   bigint REFERENCES chunks(id) ON DELETE SET NULL,
    quote      text NOT NULL DEFAULT '',
    verified   boolean NOT NULL
);

CREATE TABLE eval_runs (
    id               bigserial PRIMARY KEY,
    model_config_id  bigint NOT NULL REFERENCES model_configs(id),
    git_sha          text NOT NULL,
    git_dirty        boolean NOT NULL DEFAULT false,
    testset          text NOT NULL,
    testset_sha256   char(64) NOT NULL,
    corpus_version   text NOT NULL,
    summary          jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE eval_results (
    id           bigserial PRIMARY KEY,
    run_id       bigint NOT NULL REFERENCES eval_runs(id) ON DELETE CASCADE,
    question_id  text NOT NULL,
    metrics      jsonb NOT NULL,
    UNIQUE (run_id, question_id)
);
