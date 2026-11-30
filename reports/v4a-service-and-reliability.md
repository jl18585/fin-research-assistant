# V4a delivery report: service and reliability

Date: 2026-11-25 (UTC). Code: branch `dev`; for the version at the time this report was committed see the commit history; the code version behind each result is given in the table below.

| Run | Location | Content |
|---|---|---|
| CI (every push) | GitHub Actions `ci`, for example run 45515835108 (code `5baa3e3`) | 385 tests; end-to-end check over HTTP after `docker compose up`; 20-question smoke |
| First load test | `ci-results` branch `v4-load/20261124T232408Z_6a60e48/` | 1 and 4 API processes |
| Load test before and after the optimisation | `v4-load/20261124T235707Z_5c98b79/` | two BM25 implementations, same machine, same data |
| Fault injection | `v4-faults/20261125T002001Z_c373d3a/` | four faults |
| Real model through the service (addition, section 8) | `v4-real/20261125T003906Z_69a2335/` | the V3 configuration through the API: 20-question smoke + load test at concurrency 1 and 5 |

Summary files: `reports/evidence/v4a-load-summary.json`, `v4a-load-first-summary.json`, `v4a-faults.json`, `v4b-real-model.json`.
V4a itself had no model cost (everything used the stub model); the additional run of section 8 cost $0.24.

**Added 2026-11-25**: after the project lead's approval, the accepted V3 configuration has been run through the service with the real model (section 8). The statements in sections 2, 5 and 7 that it "has not been run through the service yet" and that "the real-model group was not done" describe the state before this addition; the original text is kept, and section 8 holds the conclusion.

## 1. Goal and scope

Wrap the offline pipeline of V0–V3 as a service and show with load-test and fault-injection data that it is reliable (A6 and A7 of the original plan): over HTTP, upload a report, query ingest progress, ask a question and get an answer with citations and the calculation steps, and query past answers and evaluation results.
Eight thresholds were written before starting (`docs/version-plan.md`, V4-1 … V4-8). The real-model load test, online deployment and the trial with fellow students (V4b) need the project lead's decision and are not part of this delivery.

## 2. Completion status and deliverables

**All eight thresholds are met.** Five points affect how this result should be read; they are written under the table in section 5 and should be read with it. The most important one: **the accepted V3 configuration (hybrid retrieval + real model) has not been run through the service yet**; what ran through the service in this version is keyword retrieval plus the stub model.

| Item | Status |
|---|---|
| Six endpoints, API key, request id carried throughout, uniform error format (R6.1, R6.5) | Verified (CI, FastAPI test client + full set of containers) |
| Background ingest: claiming, retry with backoff, reaping on timeout (R6.3) | Verified; **Procrastinate was not used**, see section 3 |
| Three layers of deduplication (R6.4, R6.10) | Verified: the same file uploaded 10 times concurrently, 1 document, 1 job |
| No half-finished output on model failure (R6.6) | Verified (API tests + fault injection) |
| Answer cache and expiry (R7.3) | Verified, tests in CI |
| Segment timing (R7.4) | six segments recorded and stored with the answer; OpenTelemetry is wired to the API only, **no SDK or exporter is configured, and export is not verified** |
| Load test (R7.1) and one optimisation (R7.5) | the stub-model group is done; **the real-model group was not done** (awaiting a decision) |
| Four fault injections (R7.2) | 4 / 4 as expected, each run once |
| `docker compose up` starts everything (R6.9) | Verified, 51 s in CI from start to the end of the end-to-end check |
| CI: type check → unit → integration → 20-question smoke (R6.8) | Verified; the smoke uses the stub model and checks the plumbing, not answer quality |
| Embedding job | Implemented; its tests run only in CI (which has pgvector); the full set of containers has vectors off by default |

Code: `app/service/` (`jobs.py`, `uploads.py`, `tasks.py`, `questions.py`, `runtime.py`, `log.py`), `app/api/`, `app/worker.py`, `app/trace.py`, `app/llm/stub.py`,
migrations `0005_service.sql`, `0006_chunk_terms.sql`, `docker-compose.yml`, `loadtest/`, `scripts/e2e_http.py`, `scripts/api_smoke.py`, workflow `service-run`.

## 3. Implementation and key choices

- **Layering.** `app/service` depends only on the database abstraction and plain values and knows nothing of HTTP, so it can be tested on the development machine's PostgreSQL (FastAPI cannot be installed there); `app/api` is a thin layer.
- **The job queue lives in the `ingest_jobs` table.** Claiming is one `UPDATE … FOR UPDATE SKIP LOCKED`; a failure is retried with backoff of 2, 4, 8 … seconds up to the limit; a job running past its time limit is taken to mean the worker has died and is put back in the queue;
  finishing only recognises a job that is "still running and owned by this process", so a process that wakes up after being reaped cannot change the result of the new attempt; a process that has reconnected immediately puts back the jobs it holds. Every operation is a single SQL statement.
- **Three layers of deduplication.** `Idempotency-Key` (the same key with a different file returns 409); unique file sha256; at most one job of a kind queued or running per upload (partial unique index). The upload record and its first job are created by the same statement,
  so concurrent identical requests either create both or find both.
- **No half-finished output on failure.** When a model call fails or the reply is unusable, the API returns 504 / 503 / 502 with a fixed error code, the stored row has no answer text or conclusions, and nothing is cached.
- **The cache key** contains the question, the configuration and the corpus version; the corpus version is computed from the ids, version numbers and hashes of all ready filings, so any filing ingested or issued in a new version invalidates old answers.
- **Where this differs from the original plan** (all within scope and reversible; reasons below):

| Original plan | Actual | Reason |
|---|---|---|
| Procrastinate | a queue implemented by us in PostgreSQL | it can be neither installed nor run on the development machine, so debugging would have gone back and forth through CI; the semantics needed (retry, backoff, timeout, queue lock) are covered by 8 tests (7 of them against a real PostgreSQL, including concurrent claiming and concurrent enqueueing) |
| Locust | a closed-loop load script written with the standard library | the same model (a fixed number of users, each sending the next request after receiving a reply), nothing to install, every sample kept |
| Alembic | the repository's SQL migration runner is kept | 6 migrations are already in use; no rewrite for the sake of the name |
| testcontainers | CI's PostgreSQL service container + a separate schema per test module | it is a real PostgreSQL all the same |
| Full Stack FastAPI Template, users and JWT | the template was not used; an API key is used | the repository already has its own structure; what A8 asks for is also keys issued per user |
| Using Toxiproxy to make the model API time out | the model API is replaced by a stand-in service that can "accept the request and not reply", while the server still goes through the real HTTP client | no requests are sent to the real API; Toxiproxy is used on the database side |
| 5 minutes per load level | 2 minutes per level | CI runner time; five levels in two groups take about 21 minutes in all |

## 4. Problems and how they were solved

**(1) Throughput capped at 20 concurrent users; the bottleneck was the BM25 query.**
- Symptom: in the first load test a question took 0.87 s at 1 concurrent user (of which the model is a fixed 0.8 s); by 20 concurrent users throughput stalled at about 15 questions/s, and at 50 concurrent users p95 was 5.0 s.
- Locating it: in the segment timing only "retrieval" grew with concurrency (59 ms → 473 ms → 1.7 s), while model and validation did not change; raising the API processes from 1 to 4 left the figures unchanged, so it was not the API process or the GIL.
  The retrieval segment is almost entirely one BM25 query: it unpacked the whole term list of every candidate chunk (about 90 terms per chunk) to count the occurrences of the few terms in the question.
- Tried: more API processes (no effect, see above).
- Solution: when a chunk is ingested a trigger writes its term frequencies to the `chunk_terms` table, and BM25 reads only the rows for the terms the question uses (migration 0006). Same input, same formula.
- Verification: on the local V1 corpus, for all 198 questions of the three test sets (209 queries) the chunk ids and scores of the old and new implementations are exactly the same; the before/after load test on the same CI machine and the same data is in section 5:
  at 50 concurrent users throughput 8.98 → 35.24 questions/s, p95 9.19 → 1.74 s.
- Cost: on the V1 corpus 1.36 million rows and 227 MB (the chunk table itself is 53 MB); ingest is slower (21 filings 21.4 s → 35.5 s; the two runs were not on the same machine, so only the order of magnitude is meaningful).

**(2) The psql backend does not support a query that begins with a data-modifying CTE.** The `psql` backend used on the development machine wraps a query in its own CTE to fetch JSON, and the upload statement that "creates the upload record and the job" therefore failed.
The query's own CTEs are lifted to the same level as the wrapper (`_split_ctes`), with a unit test; both backends run in CI.

**(3) After a database disconnect, in-flight jobs waited for the timeout before being retried.** The first design relied on "reaping on timeout" alone. Changed so that a worker, once reconnected, immediately puts the jobs still "running" under its name back in the queue (`jobs.release`).
In fault injection, with the database cut for 6 seconds in the middle of ingest, the job was retried successfully about 2 seconds after the connection came back.

**(4) The failure reason for an encrypted PDF was hard to read.** In fault injection the job's error was `PdfminerException: PDFPasswordIncorrect`. A plain sentence is now put in front ("the PDF is password-protected and cannot be read"), with a test; this change came after the fault-injection run, and the injection was not run again.

Problems not solved are in section 7.

## 5. Actual metrics

**Thresholds**

| # | Metric | Definition | Baseline | Target | Actual | Run conditions / evidence |
|---|---|---|---|---|---|---|
| V4-1 | One command starts everything | over HTTP after `docker compose up`: upload → ingest → answer with citations | at V1 only the database plus a smoke script (42 s) | pass, ≤ 15 minutes | pass; start-up 47 s, 51 s to the end of the check | CI job `compose`, including the image build; a second pass after a restart on the same data volume also passes |
| V4-2 | Concurrent duplicate uploads | the same file 10 times concurrently, half with the same `Idempotency-Key` | none | 1 document, 1 job, the same job for all 10 requests | `uploads=1 parse_jobs=1 documents=1`, the same job in all 10 responses, 1 of them `created` | every CI run, over HTTP; plus one test each at the service layer and the API layer |
| V4-3 | Fault injection | the expected behaviour for each of the four faults | none | 4 / 4, no duplicates, nothing lost | 4 / 4 (see the table below) | `v4a-faults.json`, once each |
| V4-4 | No half-finished output | timeout, rate limit, 5xx, reply that is not JSON | already there at the pipeline layer (V0) | all are clear errors; no unvalidated answered row in the database | 504 / 503 / 502 / 502, only the error in the response; in the database 0 "failed rows with an answer" and 0 "answered without validation" | 4 API test cases + fault injection |
| V4-5 | Load test | concurrency 1 / 5 / 10 / 20 / 50, 120 s each, cycling 30 questions, stub model fixed at 0.8 s | the first load test | all five levels complete, error rate ≤ 1%; bottleneck identified and one before/after optimisation given | error rate 0; before and after in the table below | CI runner with 2 cores and 8 GB, load script on the same machine as the service |
| V4-6 | The service does not change answers | 20 questions through the API compared with calling the pipeline directly | none | 20 / 20 | 20 / 20 identical (19 answered, 1 abstained; all 19 answers carry citations and quoted text and pass validation) | CI, 8 real filings, stub model |
| V4-7 | Cache invalidation | ask again after a new version is ingested | none | test passes in CI | pass: the cache is not used, citations point to the chunks of the new version, the old chunks no longer exist | `tests/test_service_questions.py`; the end-to-end script checks it once more over HTTP |
| V4-8 | Tracing | segment latency of a single request | the pipeline had only three numbers, retrieval / model / validation | all six segments recorded, breakdown chart in the README | all six present (one question with reranking and calculation: parsing, retrieval, reranking, model ×2, tools, validation), non-overlapping, stored with the answer | `tests/test_trace.py`; the chart is taken from the load test |

**Load test: same machine, same data (21 filings; the same filings parse into 4,503 chunks on the development machine), before and after the optimisation**

| Concurrency | Before: throughput (questions/s) | Before: p50 / p95 (s) | Before: mean retrieval (ms) | After: throughput | After: p50 / p95 | After: mean retrieval |
|---|---|---|---|---|---|---|
| 1 | 1.08 | 0.92 / 1.02 | 106 | 1.20 | 0.83 / 0.84 | 11 |
| 5 | 4.92 | 0.99 / 1.30 | 186 | 5.83 | 0.86 / 0.91 | 18 |
| 10 | 8.14 | 1.11 / 1.92 | 382 | 11.39 | 0.87 / 0.97 | 24 |
| 20 | 8.84 | 2.14 / 3.67 | 1,366 | 19.84 | 1.01 / 1.20 | 63 |
| 50 | 8.98 | 5.47 / 9.19 | 3,546 | 35.24 | 1.39 / 1.74 | 102 |

130–4,229 requests per level, all HTTP 200. The model segment is fixed at 804–821 ms, validation 2–7 ms, parsing under 0.1 ms.
The first load test (another runner, old implementation): at 50 concurrent users 15.2 questions/s and p95 5.0 s, a good deal better than "before" in the table above — the same code differs by up to 1.7 times between runners, so the before/after comparison uses only the two groups of the same run.

![Load-test curves](../docs/img/v4a-load.png)

![Latency breakdown of a single request](../docs/img/v4a-request-breakdown.png)

**Fault injection**

| Fault | How it was injected | Expected | Observed | Recovery |
|---|---|---|---|---|
| Model API does not reply | the stand-in API accepts the request and does not reply (client timeout 3 s, 2 attempts); 429 and 500 also tested | a clear error after retrying, no hang, nothing half-finished | 8 / 8 requests 504 `model_timeout`, 8.07 s each (3 + 2 + 3); 429 → 503, 500 → 502; nothing half-finished in the database | the next request after the API recovers succeeds at once (0.05 s), then 323 requests with no error |
| Database disconnect | Toxiproxy stops forwarding for about 24 s | fail fast, reconnect automatically on recovery | 3,865 / 3,865 requests 503 `database_unavailable`, longest 0.02 s; `/healthz` 503 | success within 0.04 s of forwarding resuming, no restart needed; then 320 requests with no error |
| Database cut in the middle of ingest | cut for 6 s while the worker parses a 10-K | the job is retried successfully and ingested once only | the job succeeds on attempt 2; 1 document, 298 chunks, no duplicate chunk numbers, 1 job | about 2 s after the connection comes back |
| Invalid file | empty file, over the size limit, HTML renamed .pdf, encrypted PDF | the job is failed with a readable reason and other jobs are unaffected | the first three are rejected at upload (422 / 413 / 415, with a reason, no job created); the encrypted PDF's job is failed after 1 attempt, with a reason; a normal file uploaded at the same time is ingested successfully | — |
| Worker killed | SIGKILL while parsing a 4.9 MB 10-K (job time limit 20 s) | the job is claimed again and ingested once only | after the kill the job still shows as running and the document has 0 chunks; after restart attempt 2 succeeds; 1 document, 344 chunks, no duplicates | 25.2 s from the kill to success (of which 20 s is the time limit) |

A stretch of steady questions before and after the injections serves as a control: 334 requests with no error before, 317 requests with no error after everything finished.

**How to read these figures**

1. **What ran through the service is not the accepted configuration.** The full set of containers defaults to keyword retrieval plus the stub model; what V3 accepted is hybrid retrieval (which needs vectors) plus Claude Haiku 5.5. The two share the same pipeline and the same validator,
   and V4-6 shows that the service layer does not change answers, but the complete path "service + vectors + real model" has not been run. Closing this needs one real-model smoke (20 questions, about $0.07), listed among the decision items in section 7.
2. **The load test measures the service's own overhead.** The model is replaced by a stub fixed at 0.8 s; the real model takes 5–8 s per question and is rate-limited, at which point the bottleneck is on the model side, so the throughput in this table cannot be taken as the capacity of the real service.
3. **The machine is small and the load script shares it with the service.** On a 2-core runner the load script itself uses CPU; runners differ by up to 1.7 times. Figures are comparable only within the same run.
4. **Each fault was injected once only**; the behaviour was as expected, but with no repeats nothing can be said about the distribution of recovery time.
5. **Invalid files are handled one step earlier than in the original plan**: three of the four kinds are rejected at upload instead of becoming failed jobs. This is deliberate, but it differs from the wording of the original plan.

## 6. Verification and reproduction

```bash
# Service-core tests (development machine, local PostgreSQL 16): 372 passed, 5 skipped (they need FastAPI / pgvector / langgraph; all run in CI, run 45515835108 has 385 passed, and 1 more was added afterwards)
bash scripts/dev_db.sh
FRA_TEST_DATABASE_URL=postgresql://fra:fra@127.0.0.1:5432/fra python -m pytest -q

# The whole service (needs Docker)
docker compose up -d --build --wait
python scripts/e2e_http.py --base http://127.0.0.1:8000 --key local-dev-key        # V4-1, V4-2, V4-7
python loadtest/seed.py --raw <checkout of the corpus-raw branch> --tickers PEP VZ --limit 8
python scripts/api_smoke.py --tickers PEP VZ --n 20                                 # V4-6

# Load test and fault injection: change runs/service/request.json and push to dev, executed by the service-run workflow; local equivalents
python loadtest/drive.py --request runs/service/load-request-5c98b79.json --raw <corpus-raw> --out out/
python loadtest/faults.py --raw <corpus-raw> --out out/
python loadtest/plot.py <ci-results>/v4-load/20261124T235707Z_5c98b79/              # the README's two charts

# Switching between the old and new BM25 implementations
FRA_BM25=unnest | terms
```

API: `POST /v1/documents` (multipart: file, company, ticker, form_type, fiscal_year, optional fiscal_period, report_date, doc_key, source_url, aliases; optional `Idempotency-Key`) → 202 and a job;
`GET /v1/jobs/{id}`; `POST /v1/questions` (`{"question": …, "orchestration": "fixed" | "agent"}`); `GET /v1/answers/{id}`; `GET /v1/eval-runs`; `GET /healthz`.
All except `/healthz` need an API key (`Authorization: Bearer …` or `X-API-Key`). Environment variables are at the top of `app/service/runtime.py`.

Representative failure cases (all injected; the raw records are in `v4a-faults.json` and `logs_tail.txt` in the same directory): model does not reply → 504 after 8.07 s; database cut → 503 within 0.02 s; encrypted PDF → job failed.

## 7. Limits and next steps

**Remaining defects and technical debt**

- Above 40 concurrent users requests queue outside the thread pool (at 50 concurrent users the mean handling time is 0.96 s while the client sees a p50 of 1.39 s); every request opens a new database connection and there is no connection pool. After the optimisation this is the next bottleneck; it has not been dealt with.
- When a job exceeds its time limit but its process is in fact still alive, another process starts on the same file; the latecomer's finish is ignored, but two processes writing the chunks of the same file at once has not been tested.
- Reaping on timeout is triggered by a worker's loop or by someone querying the job's status; nothing is reaped while all workers are stopped.
- In real-model mode the results of search-term rewriting are cached in process memory with no upper bound.
- An uploaded file is read into memory whole (limit 50 MB); there is no per-user call cap (required by A8, part of V4b).
- OpenTelemetry has no SDK or exporter configured.
- `chunk_terms` takes more than four times the space of the chunk table; dropping one of its indexes has not been tried.
- The defects listed in the V3 report are all still there (citation pointing to a neighbouring chunk, the conclusion sentence of two-part questions, the definition of the quick ratio, and so on).

**Matters for the project lead to decide** (the same three as raised in the V3 report; item 1 has been filled out)

1. **One run of the real model through the service**: (a) 20-question smoke, running the accepted V3 configuration (vectors + Haiku 5.5) through the API and comparing with direct calls, about $0.07; (b) low-concurrency load test (concurrency 1 and 5, 2 minutes each), about $0.6–0.9.
   The whole project now stands at about $5.04: with (a) only, about $5.1; with both (a) and (b), about $5.7–6.0, close to or slightly above the $6 estimate.
2. **Online deployment** (R8.1): needs a cloud host or a hosted-platform account, with both the money and the credentials provided by the project lead; or a decision not to go online and to deliver with `docker compose` plus CI verification.
3. **A two-week trial with 5–10 people** (R8.3, R8.4): the project lead needs to find them; depends on item 2.

**Next steps** (those that do not depend on the decisions above): connection-pool and thread-pool settings, and another measurement; the validator's handling of "citation points to a neighbouring chunk" (left over from V3); the item-by-item check of the whole project against the requirement list.

## 8. Addition: the real model run through the service (2026-11-25, V4b item 1 a and b, approved by the project lead)

Run: `ci-results` branch `v4-real/20261125T003906Z_69a2335/` (code `69a2335`). The full set of containers was started with `FRA_LLM=anthropic` and `FRA_EMBEDDER=fastembed`,
and the configuration is the `v3-fixed-k20-haiku55` that V3 accepted (hybrid retrieval, search terms rewritten by the model, primary statements placed first, cross-filing rules, Claude Haiku 5.5, prompt v0.5, validation on, prompt caching on).
21 filings of PepsiCo, Verizon and AMD were uploaded through the API, and the worker parsed them and wrote the vectors (4,503 chunks, all taken from the vector cache left by evaluation runs, 11 s; without the cache they would have to be computed).

**(a) 20-question smoke (each question through `POST /v1/questions`)**

| Metric | Definition | Baseline (the same configuration called directly) | Through the service |
|---|---|---|---|
| Correct | 9 multi-document questions and 8 self-written calculation questions graded automatically on the key values, with ranking and direction checked by hand; 3 fact questions graded by hand | 20 / 20 (the two evaluation runs `v3-postfix` and `v3-regress-v2`) | **20 / 20** |
| HTTP 200 / answered | | — | 20 / 20, all answered |
| Cost | total for the 20 questions | $0.067 | $0.068 ($0.0034 per question) |
| Latency per question | timed at the client | 2.1–13.5 s | 1.9–10.2 s, median 5.7 s |

The configuration name recorded in the database is `v3-fixed-k20-haiku55` and the embedding model `BAAI/bge-small-en-v1.5`; the 16 questions with a calculation each took 3 model calls plus 1 tool call, and the segment timing is complete.
Grade file `eval/grades/v4-real-smoke_20261125T003906Z_v3-fixed-k20-haiku55.json`. All 20 questions have been run before, so this is development use; the limit that the questions are on the easy side is the same as in V3.
The two paths each call the model and the replies are not the same batch, so what is compared is right or wrong, not word-for-word identity (word-for-word identity is covered by the stub-model comparison of V4-6 in section 5).

**(b) Load test (closed loop, answer cache off, cycling 30 questions, 120 s per level, total request cap 140)**

| Concurrency | Requests | Error rate | Throughput (questions/s) | p50 / p95 / max (s) | Mean model segment | Mean retrieval | Mean validation |
|---|---|---|---|---|---|---|---|
| 1 | 17 | 0 | 0.142 | 5.97 / 12.48 / 15.41 | 6.88 s | 164 ms | 7 ms |
| 5 | 106 | 0 | 0.883 | 5.22 / 9.63 / 17.98 | 5.57 s | 203 ms | 8 ms |

- All 123 requests returned HTTP 200 and were answered; no rate limiting was met.
- **Cost per successful answer** (the original plan's definition: model cost ÷ number of answered results that passed validation): $0.175 ÷ 123 = **$0.0014**. It is lower than the smoke's $0.0034 because the 30 questions cycle and the same question recurs within minutes,
  so the shared context is billed at the cache price: estimated from token counts without the cache it is $0.0039 per question, and the actual figure is $0.0014. In real use questions do not repeat, and $0.003–0.004 should be assumed.
- 97% of the time is in model calls; the service itself (retrieval plus validation) takes about 0.2 s. With vector retrieval and search-term rewriting the retrieval segment is more than ten times that of the keyword configuration (164 ms versus 11 ms), but it is still small next to the model.
- Throughput at concurrency 5 is 6.2 times that at concurrency 1 (more than 5 times): the concurrency-5 level had more cache hits, so single calls were faster.

**Cost**: this run $0.243 (smoke $0.068, load test $0.175; the estimate was $0.67–0.97, and the actual figure is lower because of the caching described above). About **$5.28** for the whole project so far.

**Limits**: run once only; concurrency at most 5 and 2 minutes per level, samples of 17 and 106, so p95 shows only the order of magnitude; the concurrency at which rate limiting appears was not reached; the answers in the load test were not graded right or wrong (only the status was looked at).
The Agent orchestration has not been run through the service with the real model.

**Update to the conclusions above**: section 2 "the accepted V3 configuration has not been run through the service yet", point 1 of "How to read these figures" in section 5, and R7.1 "the real-model group was not done" — now done, with the results above.
Decision item 1 of section 7 is closed; item 2 (online deployment) is still being considered by the project lead, and item 3 (the trial) depends on item 2.
