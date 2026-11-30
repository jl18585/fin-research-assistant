# Requirement list and status

Source: `project-a-financial-research-assistant.md`. Updated: 2026-11-24, after V3 acceptance (code `2d8ed1e`). Acceptance of each version: `reports/v0-acceptance.md` … `reports/v3-acceptance.md`.

Status definitions:

- **Not started**
- **In development**
- **Implemented, not verified**: the code exists and has unit tests, but has not been verified on real filings or against the agreed acceptance conditions
- **Verified**: actually run and passed, either against the acceptance conditions written in the original plan or on real data
- **Blocked**: an external condition is missing and work cannot proceed

Runs on real filings are in `reports/v0a-offline-ingest-and-keyword-retrieval.md` and `reports/v0b-html-vector-hybrid-pipeline.md` (3 10-K PDFs + 1 10-Q HTML).
"Verified" means verified only within the scope stated in the notes column.

## Data ingestion (A1)

| # | Requirement | Status | Notes |
|---|---|---|---|
| R1.1 | Download 10-K / 10-Q, keep the raw file and its source address, identify ourselves in requests | Verified (4 filings) | FinanceBench PDFs are fetched at a pinned commit; for EDGAR the address is resolved from CIK, form type and period and then downloaded, requests carry `SEC_USER_AGENT` at 0.25 s intervals; sha256 pinned in `corpus/v0.json` |
| R1.2 | Parse PDFs page by page and keep page numbers | Verified (3 PDFs) | pdfplumber; page numbers align with all 23 FinanceBench evidence items. The comparison with PyMuPDF and Docling was not done |
| R1.3 | Split HTML into sections by Item | Implemented, run on 1 real 10-Q | `app/ingest/html_parser.py`; sections carry the Part; the section sequence was read by a person and 8 in-table values were checked; no systematic sampling |
| R1.4 | Tables as their own chunks, converted to Markdown, not cut apart | In development | Three spot checks of 10 tables each: cut apart 1 / 0 / 0, wrong unit status 0 / 2 / 1. The third meets V0-3, but each check turned up a new kind of error |
| R1.5 | File deduplication by sha256 | Verified | unique constraint on `documents.sha256`; ingesting real files again adds no rows |
| R1.6 | Chunk-level near-duplicate check | Implemented, not verified | tested on synthetic text |
| R1.7 | Split by section and then into 300–500 tokens, with overlap and metadata | Implemented, not verified | run on 3 filings (1162 chunks), Item section sequence correct; chunk-level metadata has not had its 30-chunk spot check; token counting is a regex approximation |
| R1.8 | Store XBRL financial data separately as a source for checking numbers | Implemented, not verified | `financial_facts` table and load script; on the development machine 1,542 facts ingested, 1,535 found in the parsed tables; the result on Actions awaits run 4 |
| R1.9 | Acceptance: metadata correct for ≥ 95% of a 30-chunk sample, tables not cut apart | Not started | |
| R1.10 | Acceptance: ingesting the same file again adds no rows | Verified | 3 filings; integration tests cover both database backends |
| R1.11 | Acceptance: record the number of files, chunks, parse failures and their causes | Verified (4 filings) | `documents.parse_stats`, `documents.error`, ingest report JSON |

## Retrieval (A2)

| # | Requirement | Status | Notes |
|---|---|---|---|
| R2.1 | PostgreSQL full-text search (tsvector + GIN) | Verified | `app/retrieval/keyword.py`; with filters, Recall@10 = 11/15 on 15 questions; ranking is `ts_rank`, not BM25 |
| R2.2 | pgvector vector search (HNSW, cosine), embedding model version pinned and recorded | Verified | pgvector HNSW, cosine; bge-small-en-v1.5 (fastembed 0.9.1), version written to `model_configs` and `run.json`; Recall@10 = 12/15 on 15 questions |
| R2.3 | RRF hybrid retrieval | Verified (with a defect) | `app/retrieval/search.py`; Recall@10 = 12/15 on 15 questions. RRF can push evidence ranked first in only one list out of the top 10, see the V0b report 4.3 |
| R2.4 | Parse company / fiscal year / form type from the question as filters | Verified (V0 scope) | when the filters return nothing the fiscal year is dropped and the search repeated; the validator allows a report to cover the outlook for the next fiscal year |
| R2.5 | Optional: cross-encoder reranking | Verified | none of four cross-encoders beat the first stage on the development set, at 8–47 s per question; not adopted (2026-11-24, run 3) |
| R2.6 | Acceptance: Recall@5/10/20 for three retrieval methods × with and without filters, by question type, with a written conclusion | In development | three retrieval methods × with and without filters measured on 15 questions; recall computed by page overstates (V0 acceptance report 4.3), V1 switches to passage level |

## Tools and orchestration (A3)

| # | Requirement | Status | Notes |
|---|---|---|---|
| R3.1 | `search_reports` tool | Verified (V3 acceptance) | in the fixed pipeline it is `search()`; in the Agent it is a search action the model can call (company, fiscal year, form type, search terms), at most 8 chunks of new content per call plus that filing's primary statements (`app/orchestration/agent.py`) |
| R3.2 | `compute` tool: whitelisted formulas + restricted expressions, inputs bound to chunk_id, unit handling | Verified (V2 acceptance) | wired into the fixed pipeline (`app/orchestration/calc_stage.py`). Holdout set, 3 rounds: calculation questions 21, 23, 22 / 25 correct, inputs agree with the XBRL reference inputs 22 / 22, 20 calculations sampled by hand all correct. Defect: when a constant is treated as an input that needs a source the calculation is voided (2 times) |
| R3.3 | Fixed-pipeline orchestration | Verified (V2 scope) | retrieve → plan → compute in code → answer → validate; over 168 question runs on the holdout set, 2–4 model calls per question, 1 failure (an extra field in the reply) |
| R3.4 | LangGraph Agent orchestration (≤ 6 steps) | Verified (V3 acceptance) | `app/orchestration/agent.py`, LangGraph `StateGraph`, at most 6 steps, tools are search and compute, the same validator as the fixed pipeline. Holdout set, 3 rounds, 17/18; all 63 question runs of the acceptance run were driven by LangGraph. On V2's fact questions it got 2 fewer right than the fixed pipeline (13/15), so V3-4 is not met for the Agent |
| R3.5 | Acceptance: both orchestrations run over the test set, recording tool-call sequence, latency and tokens | Verified | both orchestrations ran over the V3 holdout set (3 rounds) and V2's 88 questions (1 round); the answer file records, per question, each Agent step's action, the filings and chunks searched, calculations, number of calls, latency and tokens (`raw_calc_plan`, `filters.searches`) |

## Output validation (A4)

| # | Requirement | Status | Notes |
|---|---|---|---|
| R4.1 | Structured answer JSON | Verified | all 42 real model answers pass schema validation |
| R4.2 | Citations exist and the quote is a substring of the chunk text | Verified (a defect, since fixed) | on real output: every quote checked out; inconsistent ways of writing citation numbers caused 4 / 42 false blocks, parsing was relaxed and confirmed by replay. Structured output should be used instead |
| R4.3 | Numbers appear in a cited chunk or are traceable compute output | Verified, with one hole | V2 holdout set: every accepted calculation is traceable; but in the answer text one amount the model estimated itself (rounded to two digits) passed the check through the tolerance, 1 / 168. Not fixed |
| R4.4 | Abstain when evidence is insufficient and say what is missing | Verified (V0 scope) | abstained on 15 / 15 runs of unanswerable questions; but on answerable questions with insufficient evidence the model sometimes answers instead of abstaining (V0 acceptance report 4.4) |
| R4.5 | Acceptance: all 20 bad answers blocked | Verified | 22 / 22, synthetic chunks; the false-block rate on real model output was not measured |

## Test set and evaluation (A5)

| # | Requirement | Status | Notes |
|---|---|---|---|
| R5.1 | A test set of about 120 questions (35 fact / 30 numeric / 30 multi-document / 25 unanswerable) with reference evidence | In development | V1: 68 questions (38 fact, 30 unanswerable). V2: 88 questions (58 calculation, 15 fact, 15 unanswerable). The holdout sets of both have been used. Multi-document questions were left to V3. V3: 42 questions (36 multi-document, 6 unanswerable). The three sets total 198 question entries, most of them self-written; the 36 multi-document questions reach the plan's "about 30" but are on the easy side. Added 2026-11-25 (notes in `eval/testset/README.md`): the external FinQA questions, 1,824 (holdout 500, development 150, reserve 1,174), and the remaining 95 FinanceBench questions (72 in scope) are converted; FinQA has been checked without the model, and none has been run with the model yet; the 198 own questions are augmented into 1,123 rows (960 rewordings, 137 new questions of the same forms, 26 unanswerable). |
| R5.2 | Grading: numeric within 1% error; text questions graded by a person or a model with 30 questions re-checked; unanswerable questions graded on abstention | In development | numeric questions graded automatically (1% or equal after rounding, `eval.run_eval.numeric_answer_correct`), direction checked by a person; fact questions and FinanceBench calculation questions graded by hand, one person, no second check |
| R5.3 | Retrieval comparison experiment | Verified | 7 retrieval configurations compared on V3's 36 multi-document questions (number of questions with every input passage in the top 30 chunks: 7, 9, 6, 10, 21, 22, 33); table in the README and `reports/v3-acceptance.md` section 5. The measure is on the strict side (only the chunks the reference names count) |
| R5.4 | Orchestration comparison: fixed pipeline vs Agent | Verified | holdout set of 21 questions × 3 rounds: fixed pipeline 16/18, Agent 17/18, wrong answers 0 for both; $0.0036 versus $0.0049 per question. Conclusion: fixed pipeline as default, Agent optional. The questions are on the easy side and the two differ by 1 question, not enough to rank them |
| R5.5 | Validation on/off comparison | Verified | compared on 15 saved rounds of real answers (validation off = take the model's raw output as is): of 234 model answers the validator changed 11 (9 were false blocks or false deletions, fixed; 2 were non-verbatim quotes, rightly blocked), none of them a fabrication stopped; the wrong-answer rate does not fall because of validation. See `reports/v1c-after-acceptance.md` |
| R5.6 | Analysis of ≥ 15 failure cases, root causes counted in fixed categories | Verified | `eval/failure_summary.py`: 59 cases in 43 grade files (134 question runs), counted under 11 fixed root causes; 5 screened questions are left out. `reports/v3-acceptance.md` section 5 |
| R5.7 | Acceptance: `python eval/run_eval.py --config <id>` produces results in one command and writes them to `eval_runs` | Verified | `eval/run_eval.py --config <name>` in 3 complete runs on Actions, writing to `eval_runs`, `answers`, `citations` |
| R5.8 | Acceptance: three tables in the README (retrieval, orchestration, failure root causes) | Verified | the README's three tables: retrieval, orchestration, failure root causes |

## Service (A6)

| # | Requirement | Status |
|---|---|---|
| R6.1 | Six endpoints (documents, jobs, questions, answers, eval-runs, healthz) | Verified (V4a) | `app/api/main.py`, six endpoints; API key; uniform error format. Checked in CI once with the FastAPI test client and once with the full set of containers |
| R6.2 | Data model of seven tables and Alembic migrations | Verified, Alembic not used | eight tables (`uploads` and `chunk_terms` added), 6 SQL migrations run by `app/db/migrate.py`; not switched to Alembic (V4a report section 3) |
| R6.3 | Background ingest with Procrastinate: retry, backoff, timeout | Verified, Procrastinate not used | the queue is implemented in the `ingest_jobs` table (`app/service/jobs.py`): retry, exponential backoff, per-job time limit, reaping; parsing and embedding are separate job kinds. Reasons in the V4a report section 3 |
| R6.4 | Three layers of deduplication (Idempotency-Key, sha256, queue lock) | Verified | `Idempotency-Key`, unique sha256, queue lock (partial unique index); `app/service/uploads.py` |
| R6.5 | Input validation, structured logs, request_id carried throughout | Verified | file type and size, metadata enumerations, question length; JSON logs; `X-Request-ID` written to logs, jobs and answers (the API tests check the values in the database) |
| R6.6 | Handling of model-call failures (timeout, rate limit, 5xx) without returning half-finished output | Verified (V4a) | timeout → 504, rate limit → 503, 5xx and unparseable → 502; no answer text in the response or in the database; in fault injection, with the stand-in API not replying, 8 / 8 requests got 504 after 8.07 s |
| R6.7 | Integration tests start a real PostgreSQL with testcontainers | Verified, testcontainers not used | integration tests use CI's PostgreSQL service container, one separate schema per test module; the development machine uses a local PostgreSQL 16 |
| R6.8 | CI: lint → unit → integration → 20-question evaluation smoke | Verified, smoke uses the stub model | type check → unit → integration → full-container end to end → 20-question smoke (through the API matches direct calls, all pass validation). The stub model checks the plumbing, not answer quality; there is no lint (ruff) step |
| R6.9 | Acceptance: `docker compose up` starts everything, working within 15 minutes on a new machine | Verified | `docker compose up -d --build --wait` starts db + api + worker, 47 s in CI; then upload, ingest and a question over HTTP, 51 s in total; "within 15 minutes on a new machine" is measured on a CI runner |
| R6.10 | Acceptance: uploading the same file 10 times concurrently produces one document and one job | Verified | 10 concurrent uploads (half with the same key): `uploads=1 parse_jobs=1 documents=1`, checked on every CI run |

## Reliability (A7)

| # | Requirement | Status |
|---|---|---|
| R7.1 | Load test: concurrency 1/5/10/20/50, two groups, real model and simulated model | Verified (both groups; differences from the original plan in the notes) | Stub model: concurrency 1 / 5 / 10 / 20 / 50, 120 s each, error rate 0. Real model (the V3 configuration through the service): concurrency 1 and 5, 120 s each, 17 and 106 requests, error rate 0, p95 12.5 / 9.6 s, $0.0014 per successful answer (questions repeat and hit the cache; about $0.003–0.004 without repeats). 2 minutes per level rather than 5; Locust was not used |
| R7.2 | Four fault injections (model timeout, database disconnect, invalid file, worker killed) | Verified (once each) | model not replying, database cut (while idle and in the middle of ingest), invalid file, worker killed: 4 / 4 as expected, no duplicate ingest. Three of the four kinds of invalid file are rejected at upload |
| R7.3 | Cache and expiry tests in CI | Verified | the cache key includes the corpus version; the test "ask again after a new version is ingested, citations point to the new version" is in CI; no model call on a hit. The hit rate has not been measured under real use |
| R7.4 | OpenTelemetry segment tracing | Partial | six timed segments (parsing, retrieval, reranking, model, tools, validation) that do not overlap, stored with the answer, response header `Server-Timing`; OpenTelemetry is wired to the API only, with no SDK or exporter configured |
| R7.5 | Acceptance: concurrency curves, fault-injection table, bottleneck located and one before/after optimisation | Verified (stub model) | the README has the concurrency–latency and concurrency–throughput curves and the fault-injection table; the bottleneck was the BM25 query, and after the optimisation throughput at 50 concurrent users went 8.98 → 35.24 questions/s, p95 9.19 → 1.74 s |

## Deployment and real use (A8)

| # | Requirement | Status |
|---|---|---|
| R8.1 | Deployment on a cloud host, HTTPS, API key, daily call cap | Not started (needs a cost decision) |
| R8.2 | A minimal front end | Not started |
| R8.3 | A two-week trial with 5–10 people, with records | Not started |
| R8.4 | Real questions added to the test set and reported separately | Not started |

## Final deliverables (section 8)

| # | Requirement | Status |
|---|---|---|
| R9.1 | GitHub repository, tests, CI badge, docker-compose | In development |
| R9.2 | The README's figures and tables (architecture, retrieval table, orchestration table, failure distribution, load-test curves, fault-injection table, latency breakdown) | Not started |
| R9.3 | `eval/testset/` and annotation notes | In development | `eval/testset/README.md` describes each set's source, screening rules, splits, grading definitions and limits; not yet arranged for final delivery |
| R9.4 | `eval/failures/` ≥ 15 cases | Not started |
| R9.5 | Online demo address and a 2-minute video | Not started |
