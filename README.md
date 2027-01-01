# Financial Research Assistant

Question answering over public 10-K / 10-Q filings where every conclusion cites its source
passage, every number is either in the source or the output of an auditable calculation, and
the system abstains when the evidence is not there.

Plan: `project-a-financial-research-assistant.md`. Requirements and their status: `docs/requirements.md`. Version plan: `docs/version-plan.md`. Where things stand: `docs/STATUS.md`.

## Status

V0 to V3 and the service part of V4 (API, ingest worker, load and fault tests) are delivered. V5 adds a web
interface, an MCP server and a public-demo mode; its deployment to Azure is prepared but has not run yet (`infra/README.md`). Each version has an acceptance
report in `reports/` with what was measured and how. Current state and how to pick up: `docs/STATUS.md`.

| Version | Scope | Result |
|---|---|---|
| V0 | parse, chunk, retrieve, answer, validate on 4 filings | accepted (`reports/v0-acceptance.md`) |
| V1 | fact questions over 70 EDGAR filings, citations, abstention | 7 of 8 thresholds met; wrong-answer rate 0.111 against 0.10 (`reports/v1-acceptance.md`) |
| V2 | calculations by a restricted tool, inputs traced to cited chunks | all 6 thresholds met (`reports/v2-acceptance.md`) |
| V3 | questions that need several filings; fixed pipeline against a LangGraph agent | 4 of 5 thresholds met; the agent falls 0.13 short on V2's fact questions (`reports/v3-acceptance.md`) |
| V4a | HTTP API, background ingest with dedupe, cache, tracing, load and fault tests | all 8 thresholds met with a stub model; afterwards the evaluated configuration was run through the service with the real model: 20 of 20 smoke questions correct (`reports/v4a-service-and-reliability.md`) |
| V5 | TypeScript web interface, MCP server, public-demo limits, connection pool, Azure deployment | built and tested; not deployed (`reports/v5-online-service.md`) |

The numbers below come from small, self-written or sampled question sets graded by one person. They show that the
kinds of question listed can be answered and where the system fails; they are not an overall accuracy.

### Retrieval (V3 multi-document questions, 36)

Questions for which every input passage of the reference is among the first 30 chunks. The count is strict: only the
chunk the reference names counts, although the same figure is often printed in a later filing as well.

| Retrieval | Development half (18) | Held-out half (18) | All (36) |
|---|---|---|---|
| keyword (BM25), all filings | 6 | 1 | 7 |
| keyword (BM25), filing scope from the question | 6 | 3 | 9 |
| vector (bge-small-en-v1.5), filing scope | 4 | 2 | 6 |
| hybrid (RRF), filing scope | 8 | 2 | 10 |
| hybrid + query variants written by the model | 14 | 7 | 21 |
| + primary statements pinned | 14 | 8 | 22 |
| + rules for several filings (used at V3 acceptance) | 18 | 15 | 33 |

The rules were written against the development half; the held-out half shows what they missed.

### Orchestration (V3 held-out set, 21 questions, 3 rounds; then V2's 88 questions, 1 round)

| | Fixed pipeline | LangGraph agent |
|---|---|---|
| Multi-document questions correct (of 18, every round the same) | 16 | 17 |
| Answered and wrong (of 21) | 0 | 0 |
| Unanswerable questions declined (of 3) | 3 | 3 |
| Cost per question, USD (median; min to max) | 0.0036 (0.00356 to 0.00363) | 0.0049 (0.00455 to 0.00525) |
| Model calls per question | 2.71 | 2.67 |
| Median latency | 8.3 s | 6.9 s |
| V2 calculation questions correct (of 56) | 52 | 53 |
| V2 fact questions correct (of 15) | 15 | 13 |
| V2 unanswerable questions declined (of 15) | 15 | 15 |

Same model (Claude Haiku 5.5), same rules, same tools, same validator. The questions are easy for both, and one
question in 18 does not separate them. The fixed pipeline stays the default; the agent is an option
(`"orchestration": "agent"`) for questions whose filings cannot be worked out by rule.

### Failure root causes (all graded runs, V0 to V3; one case = one question failing for one cause)

| Root cause | Cases | Instances | Cases in runs of the current system |
|---|---|---|---|
| retrieval miss | 15 | 50 | 4 |
| model read or answered beside the reference | 12 | 20 | 5 |
| validator blocked a right answer | 10 | 14 | 1 |
| abstained although the evidence was there | 9 | 20 | 1 |
| calculation (definition or expression) | 6 | 18 | 3 |
| other | 5 | 9 | 1 |
| citation does not support the claim | 1 | 2 | 1 |
| answered although it should have abstained | 1 | 1 | 0 |
| period mismatch, table parsing, unit or scale | 0 | 0 | 0 |

59 cases, 134 instances in 43 grade files. `python eval/failure_summary.py --cases` lists every case. Five questions screened out for disputed references are
not counted.

### Service: load (V4a)

Stub model with a fixed 0.8 s latency, answer cache off, 21 filings, 30 questions, closed loop, 120 s per level,
on a 2-vCPU CI runner that also runs the load generator. Every request returned 200. The first run showed
retrieval as the only segment that grew with concurrency; the BM25 query was unpacking each candidate chunk's
word list. Reading stored term counts instead gives the same scores (checked on all 198 test questions).

| Users | Before: questions/s | p50 / p95 (s) | After: questions/s | p50 / p95 (s) |
|---|---|---|---|---|
| 1 | 1.08 | 0.92 / 1.02 | 1.20 | 0.83 / 0.84 |
| 5 | 4.92 | 0.99 / 1.30 | 5.83 | 0.86 / 0.91 |
| 10 | 8.14 | 1.11 / 1.92 | 11.39 | 0.87 / 0.97 |
| 20 | 8.84 | 2.14 / 3.67 | 19.84 | 1.01 / 1.20 |
| 50 | 8.98 | 5.47 / 9.19 | 35.24 | 1.39 / 1.74 |

![Latency and throughput against concurrency, before and after](docs/img/v4a-load.png)

Where one request's time goes (six segments are recorded with every answer; with the stub there is no
calculation and no reranker, so those two are empty here):

![Time of one request by segment](docs/img/v4a-request-breakdown.png)

These numbers measure the service's own overhead. With the real model the model is the bottleneck:

| Evaluated configuration through the service (hybrid retrieval, Claude Haiku 5.5) | Result |
|---|---|
| 20 test-set questions through the API | 20 of 20 correct, as when the pipeline is called directly; 0.0034 USD per question |
| Load, 1 user, 120 s | 17 questions, no errors, 0.14 questions/s, p50 6.0 s, p95 12.5 s |
| Load, 5 users, 120 s | 106 questions, no errors, 0.88 questions/s, p50 5.2 s, p95 9.6 s |
| Where the time goes | model 5.6 to 6.9 s, retrieval 0.16 to 0.20 s, validation 0.01 s |
| Cost per validated answer in the load run | 0.0014 USD (30 questions repeating, so most of the context was billed at the cached rate; expect 0.003 to 0.004 for questions that do not repeat) |

One run, small samples; no rate limiting was met at 5 users.

### Service: fault injection (V4a, each fault injected once)

| Fault | Observed | Recovery |
|---|---|---|
| Model endpoint accepts requests and never answers (3 s timeout, 2 attempts) | 8 of 8 requests: 504 `model_timeout` after 8.07 s; 429 gives 503, 500 gives 502; no partial answer stored | next request after the endpoint answers again |
| Database connection cut for 24 s (Toxiproxy) | 3,865 of 3,865 requests: 503 `database_unavailable` within 0.02 s; `/healthz` 503 | 0.04 s after the connection is back, no restart |
| Database cut for 6 s during an ingest | job succeeds on its second attempt; one document, 298 chunks, none twice | about 2 s after the connection is back |
| Empty file, file over the size limit, HTML named .pdf, password-protected PDF | first three refused at upload (422 / 413 / 415 with a reason); the PDF's job fails with the reason; a valid file sent alongside is ingested | n/a |
| Worker killed (SIGKILL) while ingesting a 4.9 MB filing | job taken up again, second attempt succeeds; one document, 344 chunks, none twice | 25.2 s, of which 20 s is the job's time limit |

### Service: database connections (V5)

A request used to hold its own connection while it waited for the model. The pool lends one per statement
instead. Development machine with 4 vCPU, same stub, filings and questions as the load test, 20 s per level:

| 50 users | Connections at peak | Questions/s | p50 / p95 (s) | Errors |
|---|---|---|---|---|
| One connection per request | 50 | 42.1 | 1.20 / 1.52 | 0 |
| Pool of 8 | 8 | 41.6 | 1.23 / 1.50 | 0 |

It is not faster here; it makes a small managed database sufficient. The price: while the database is down, a
request waits up to 2 s before its 503, where it used to fail within 0.02 s.

## Run the tests

```bash
pip install pydantic numpy pytest pdfplumber
python -m pytest -q                                   # unit tests
bash scripts/dev_db.sh reset                          # local PostgreSQL 16, role/database "fra"
FRA_TEST_DATABASE_URL=postgresql://fra:fra@127.0.0.1:5432/fra python -m pytest -q   # + integration tests
cd web && npm ci && npm test                          # web interface
```

## Run the service

```bash
docker compose up -d --build --wait            # PostgreSQL + API and web interface (port 8000) + ingest worker; stub model
python scripts/e2e_http.py --key local-dev-key # upload, ingest, cited answer, cache, ten concurrent uploads, new version
```

Open http://127.0.0.1:8000 and enter `local-dev-key`. For work on the interface: `cd web && npm run dev`.

`POST /v1/documents`, `GET /v1/jobs/{id}`, `POST /v1/questions`, `GET /v1/answers/{id}`, `GET /v1/eval-runs`, `GET /healthz`,
and for the two clients `GET /v1/config`, `GET /v1/documents`, `GET /v1/passages/{id}`, `POST /v1/search`.
Settings are environment variables, listed at the top of `app/service/runtime.py` (`FRA_LLM=anthropic` with
`ANTHROPIC_API_KEY` for real answers; `FRA_EMBEDDER=fastembed` for vector retrieval).

## Use it from an MCP client

`app/mcp_server.py` offers four read-only tools over stdio: `list_filings`, `ask_filings`, `search_filings`, `read_passage`.
It calls the HTTP API, so the validator and the limits apply as they do in the browser. With `pip install "mcp>=2,<3"`,
for Claude Code:

```bash
claude mcp add fin-research -e FRA_BASE_URL=http://127.0.0.1:8000 -e FRA_API_KEY=local-dev-key -e PYTHONPATH=$PWD -- python -m app.mcp_server
```

## Put a public demo online

With `FRA_PUBLIC_DEMO=1` visitors can ask and read without a key, within a rate limit per address and a daily
spending cap on model calls; uploads still need one. `infra/README.md` has the Azure setup and what it costs.

## Run an evaluation on the real filings

The full run (pgvector, embeddings, EDGAR, model calls) is the `full-run` GitHub Actions workflow: change
`runs/full/request.json` on `dev`; results are committed to the `ci-results` branch. Load and fault tests are the
`service-run` workflow (`runs/service/request.json`). Locally, with PostgreSQL + pgvector and network access:

```bash
pip install pydantic numpy "psycopg[binary]" pdfplumber fastembed beautifulsoup4 lxml
SEC_USER_AGENT="Name email" bash scripts/run_all.sh /path/to/data        # ANTHROPIC_API_KEY optional
```

## Layout

```
app/tools/        compute.py, numparse.py
app/validation/   validator.py (entry point), citations.py, numbers.py, abstain.py, schema.py
app/ingest/       pdf_parser.py, html_parser.py, edgar.py, tables.py, chunking.py, dedupe.py, pipeline.py
app/db/           client.py (psycopg / psql backends), migrate.py, migrations/*.sql
app/retrieval/    search.py (entry point), keyword.py, vector.py, embedder.py, fusion.py (RRF), filters.py
app/llm/          client.py (Anthropic Messages API, retries)
app/orchestration/ fixed_pipeline.py
corpus/           v0.json (documents, sources, sha256)
eval/             configs.py, run_retrieval_eval.py, run_eval.py, apply_grades.py, replay_validation.py,
                  metrics.py, testset/v0.jsonl, grades/
web/              the web interface (React, TypeScript, Vite)
infra/            main.bicep, azure_setup.sh: the public demo on Azure
app/mcp_server.py the MCP server
scripts/          run_all.sh, build_corpus.py, build_testset_v1.py, fetch_corpus.py, ingest_corpus.py, embed_corpus.py, check_page_alignment.py,
                  sample_tables.py, dump_document.py, dev_db.sh, colab_bootstrap.sh (never run)
runs/full/        request.json (pushing a change starts the full-run workflow); runs/corpus/ starts corpus-build
reports/          stage reports and evidence
```

## Data and licences

Filings are public SEC documents; the 10-Q is downloaded from SEC EDGAR. The three V0 PDFs and eight of the twenty V0 questions come from
the FinanceBench open-source sample (https://github.com/patronus-ai/financebench, commit pinned in
`corpus/v0.json`). The project plan records that sample as non-commercial use only; the repository
at the pinned commit carries no licence file, so confirm against the dataset card before any
redistribution. PDFs are not stored in this repository.
