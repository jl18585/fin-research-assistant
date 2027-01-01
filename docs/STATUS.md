# Current status and how to pick up

Updated: 2027-01-01. A new session starts reading here.

**V5 (2027-01-01, `reports/v5-online-service.md`)**: web interface, MCP server, public-demo mode, connection pool and the Azure
deployment files are on `feature/online-service`. Open: the first deployment (`infra/README.md`, needs the project lead's Azure account).

## What exists

- Repository `jl18585/fin-research-assistant`, development branch `dev`.
- **V0 accepted** (`reports/v0-acceptance.md`).
- **V1 corpus**: 10 companies × (3 10-Ks + 4 10-Qs) = 70 original EDGAR HTML filings, `corpus/v1.json` (v1.0).
  Gzip copies of the raw files and the XBRL concept data are on the repository's `corpus-raw` branch. The project lead decided on 2026-11-23 that the corpus uses HTML, no longer PDF.
- All 70 filings are parsed and ingested on the development machine (HTML parser v5): 16,006 chunks, 0 failures. Of 5,146 tables 3,869 have a title;
  of 4,858 numeric tables 4,064 have a unit.
- **V1 test set** (`eval/testset/v1.jsonl`, 68 questions): 38 fact questions (FinanceBench, no calculation needed), 30 unanswerable questions (self-written).
  Development set 32 questions, holdout set 36 questions. The 17 FinanceBench questions that need calculation are in `v2_calculation_pool.jsonl`, kept for V2.
  **Do not run the holdout set, and do not tune on it.** Notes in `eval/testset/README.md`.
- Added to retrieval: BM25 ranking; scoping by report (`scope="report"`); cross-encoder reranking (tested, no gain); sentence-window vectors (being tested).
- XBRL values ingested (`financial_facts`) and compared with the parsed tables.
- GitHub Actions runner time: ten `full-run` runs on 2026-11-24 took about 5 hours 50 minutes in total (embedding about 2 hours 20 minutes, now cached; about 10–20 minutes per run afterwards).
- Model cost: V0 + V1 about $1.38, V2 $1.47, V3 $2.19, V4 (real model through the service) $0.24, about $5.28 in total (whole-project estimate about $6).

## V1: acceptance run done (2026-11-24), 7 of 8 thresholds met

Report: `reports/v1-acceptance.md`. Results: `ci-results` branch, `v1-holdout/20261124T154717Z_fbb31b3/`. Grades: `eval/grades/v1-holdout_*.json`.

Holdout set of 36 questions (21 fact, 15 unanswerable), 3 rounds, graded by one person:

| Metric | Threshold | Actual (each round; median) | Result |
|---|---|---|---|
| V1-1 retrieval Recall@10 (answer-key definition) | ≥ 0.80 | 16, 17, 17 / 21; 0.810 | met |
| Same, evidence-text definition (reported alongside) | — | 15, 15, 16 / 21; 0.714 | — |
| V1-2 fact-question accuracy | ≥ 0.65 | 14, 15, 15 / 21; 0.714 | met |
| V1-3 wrong-answer rate | ≤ 0.10 | 4, 4, 3 / 36; 0.111 | **not met** |
| V1-4 abstention recall / precision | ≥ 0.90 / ≥ 0.70 | 15 / 15; 0.833 | met |
| V1-5 validator false blocks | ≤ 0.03 | 0 / 55 | met |
| V1-6 citation support rate | ≥ 0.95 | 55 / 55 (round 1) | met |
| V1-7 ingest quality | spot check | 30 / 30, 10 tables complete | met |
| V1-8 reproducible | pass | pass | met |

**The holdout set has been used. These 36 questions can no longer be used for tuning or for accepting V1 again.** The development-set record is in `reports/v1b-retrieval-and-first-generation.md`.

Configuration adopted: retrieval `hybrid-bm25-rrf10-report-x`, generation `v1-hybridreportx-k30-haiku55`.
**Do not put reranking configurations in a run request** (five reranking configurations once added about 50 minutes to a run).

## The project lead's decisions of 2026-11-24

1. Closing V1: record "V1-3 wrong-answer rate not met" and move on to V2. This item is re-checked on V2's new questions.
2. V2's scope, test set, thresholds and budget ($1.5) follow the V2 section of `docs/version-plan.md`; in force.
3. Two earlier items (the definition of V1-1, the handling of disputed questions) are also recorded in `docs/version-plan.md`.
4. V2's model-cost cap is raised from $1.5 to $1.9 (the acceptance run is made with the current code, 3 rounds).

## V2: acceptance run done (2026-11-24), all six thresholds met

Report: `reports/v2-acceptance.md` (development: `reports/v2a-calculation-development.md`).
Results: `ci-results` branch, `v2-holdout/20261124T183255Z_13f9c55/`. Grades: `eval/grades/v2-holdout_*.json`.

Holdout set of 56 questions, denominator 55 after screening out v1-fb-00585 (25 calculation, 15 fact, 15 unanswerable), 3 rounds, graded by one person:

| Metric | Threshold | Actual (each round; median) | Result |
|---|---|---|---|
| V2-1 numeric-question accuracy | ≥ 0.60 | 21, 23, 22 / 25; 0.88 (FinanceBench 2 / 4, self-written 19, 21, 20 / 21) | met |
| V2-2 wrong-answer rate | ≤ 0.10 | 3, 2, 3 / 55; 0.055 | met |
| V2-3 calculations traceable | 100%, sample of 20 | all 20 correct | met |
| V2-4 input-extraction accuracy | ≥ 0.95 | 22 / 22 | met |
| V2-5 fact-question accuracy; abstention recall / precision | ≥ 0.65; ≥ 0.90 / ≥ 0.70 | 15 / 15; 15 / 15 | met |
| V2-6 validator false blocks | ≤ 0.03 | 3 / 120; 0.025 | met |

**Read this result with care**: the self-written questions are on the easy side and the 0.88 rests mainly on them; only 4 FinanceBench questions are in the denominator, and the 2 wrong ones use a different definition of the quick ratio and reach the same conclusion;
the wrong-answer rate on V1-type questions was not accepted again (v0.4 scored 5 / 36 on V1's 36 questions). **The V2 holdout set has been used and can no longer be used for tuning or for accepting again.**

Configuration adopted: retrieval `hybrid-bm25-rrf10-report-x-st`, generation `v2-calc5st-k30-haiku55` (prompt v0.5).
Code: `app/orchestration/calc_stage.py`, `app/orchestration/fixed_pipeline.py`, `app/retrieval/statements.py`, `app/retrieval/filters.py`,
`app/validation/validator.py`. Tools: `eval/v2_acceptance.py`, `eval/check_inputs.py`, `eval/trace_calculations.py`, `eval/show_for_grading.py`.

**Known defects not fixed** (to be fixed before V3 starts): a constant (a number of years) is treated as an input that needs a source, and the validator voids the calculation; an extra field in the reply makes the whole question fail;
the tolerance for amounts rounded to one or two digits is too wide, and acceptance let through 1 figure the model had estimated itself.

## V3: acceptance run done (2026-11-24), four of five thresholds met

Report: `reports/v3-acceptance.md`. Results: `ci-results` branch, `v3-holdout/20261124T213415Z_7c9a0ef/` (acceptance), `v3-regress-v2/20261124T220312Z_7bc6746/` (regression).
Grades: `eval/grades/v3-holdout_*`, `v3-regress-v2_*`. The system code was frozen at `8e936f0` for acceptance and regression.

Holdout set of 21 questions (18 multi-document, 3 unanswerable), 3 rounds for each of the two orchestrations, graded by one person:

| Metric | Threshold | Fixed pipeline | Agent | Result |
|---|---|---|---|---|
| V3-1 multi-document accuracy | ≥ 0.60 (the better of the two) | 16/18 = 0.889 | 17/18 = 0.944 | met |
| V3-2 wrong-answer rate | ≤ 0.10 | 0/21 | 0/21 | met |
| V3-3 orchestration comparison reaches a conclusion | done, with data | $0.0036 per question, 8.3 s | $0.0049 per question, 6.9 s | done: fixed pipeline as default, Agent optional |
| V3-4 no regression on V2's questions (not more than 0.10 below the V2 acceptance value) | calculation ≥ 0.78, fact ≥ 0.90, abstention ≥ 0.90 | 0.92 / 1.00 / 1.00 | 0.92 / **0.867** / 1.00 | fixed pipeline met, **Agent not met** |
| V3-5 failure-case analysis | ≥ 15 cases | 59 cases, 11 fixed root causes | | done |

- The questions are on the easy side (self-written, inputs are figures on the primary statements) and both orchestrations are near the ceiling; the V3 holdout set **has been used up**.
- Three fixes were made after acceptance (`2d8ed1e`, not counted in the acceptance figures): a year that directly follows a company name applies to that company only (scope rules and coverage check); a fourth quarter named by date still brings in the annual report; a repeated Agent search takes results from further down the ranking.
  Re-check (development use, 1 round each): on V3's 42 questions both orchestrations score 36/36 + 6/6; on V2's questions the Agent scores 14/15 on fact questions and 52/56 on calculation.
- Not fixed: when a citation points to a neighbouring chunk the validator removes the conclusion, and what is left misses the question or becomes an abstention (v2-f02, twice); on two-part questions the opening Yes/No answers the second part (v1-fb-00216, v1-fb-00807, fixed pipeline, 1 round).
- Model cost: V3 $2.19 (budget $2.5), about $5.04 for the whole project so far.

## V4a service and reliability: delivered (2026-11-25), all eight thresholds met

Report: `reports/v4a-service-and-reliability.md`. Results: `ci-results` branch, `v4-load/20261124T235707Z_5c98b79/` (load test before and after the optimisation),
`v4-load/20261124T232408Z_6a60e48/` (first load test), `v4-faults/20261125T002001Z_c373d3a/` (fault injection). This version had no model cost.

- API `app/api/main.py` (FastAPI, six endpoints, API key, X-Request-ID), worker process `app/worker.py`; `docker compose up -d --build --wait` starts db + api + worker.
- Service core `app/service/`: `jobs.py` (the queue lives in the `ingest_jobs` table: claiming with `FOR UPDATE SKIP LOCKED`, retry with backoff, reaping on timeout, queue lock), `uploads.py` (validation and three layers of deduplication),
  `tasks.py`, `questions.py` (cache, no half-finished output on failure, persistence), `runtime.py` (environment variables), `log.py`. Segment timing `app/trace.py`. Stub model `app/llm/stub.py`.
- Load testing and fault injection: `loadtest/`; workflow `service-run` (triggered by changing `runs/service/request.json`).
- BM25 term frequencies are written to a table at ingest (migration 0006 `chunk_terms`); `FRA_BM25=unnest` switches back to the old implementation; old and new scores are identical on all 198 test questions.
- Load test (stub model fixed at 0.8 s, 2-core runner): at 50 concurrent users throughput 8.98 → 35.24 questions/s, p95 9.19 → 1.74 s, error rate 0. Fault injection 4 / 4 as expected.
- **Not done**: the OpenTelemetry SDK and exporter; a connection pool; the Agent orchestration through the service with the real model.
- The development machine has no FastAPI: API tests and the whole service run only on GitHub Actions; the service-core tests also run locally.
- Procrastinate, Locust, Alembic and testcontainers were not used; the alternatives and the reasons are in section 3 of the report.

**V4b item 1 closed (2026-11-25)**: the V3 configuration (vectors + Haiku 5.5) was run through the service, `v4-real/20261125T003906Z_69a2335/`, section 8 of the report.
Smoke 20 / 20 correct; at concurrency 1 and 5, 120 seconds each, 123 requests in total with no errors, p95 12.5 / 9.6 s; cost $0.243. Driver script `loadtest/real_model.py`, request `"kind": "real"`.

Note: `runs/service/request.json` is now `"kind": "real"`; changing this file again and pushing to `dev` triggers another paid run (request cap 140, about $0.25–1).
To run the free load test or fault injection, change `kind` to `load` or `faults`.

**Awaiting the project lead's decision (V4b)**: 2. online deployment (a cloud host or a platform account) — on 2026-11-24 the project lead said this needs more thought; 3. a two-week trial with 5–10 people, which depends on item 2.

## Test-set expansion (2026-11-25, requested by the project lead: find 500+ questions externally, then augment the existing ones)

Status: the questions and documents are ready and have been checked without the model; **they have not yet been run with the model**, so there are no new accuracy figures. Notes in `eval/testset/README.md`.

- External questions `ext_finqa.jsonl`: FinQA (written by professionals, MIT), 1,824 passed screening; holdout 500 (run once only), development 150, reserve 1,174. Each question names the one report page it is about, so it measures "reading one page of tables and text and calculating", not "finding the right filing among many". 428 pages are ingested (locally); for 648 of the 650 development plus holdout questions the numbers used in the calculation are found on the parsed page; the evaluation script runs end to end on the 150 development questions with the stub model.
- External questions `ext_financebench.jsonl`: the 95 questions of the FinanceBench open sample not used so far, 72 about a 10-K / 10-Q (29 companies not in the current corpus), 1 marked exposed because its reference justification was displayed during preparation. The 57 PDFs are not ingested yet, unverified. Non-commercial use.
- Augmentation `aug_v1.jsonl`: 1,123 rows. 960 rewordings (reference unchanged; they measure sensitivity to wording and are not independent samples); 137 new questions of the same forms for other companies and years (answers recomputed from XBRL and checked to be printed in the statements); 26 unanswerable.
- A problem the augmentation found without the model: with the company written as its ticker, 22 / 161 rewordings no longer select the original filings, all of them Boeing (matching of the ticker BA had been switched off). It is switched on; the filings selected for the original 198 questions are unchanged. 11 / 146 rewordings with typos fail to select them (quarter or a month misspelled); not changed, recorded as a known limit.
- New code: `SearchConfig.docs` (the question names its filings), `scripts/build_external_finqa.py`, `scripts/build_external_financebench.py`, `scripts/augment_testset.py`, the finqa source in `scripts/fetch_corpus.py`, grading functions for FinQA.
- Check in CI without the model (`ext-finqa-check/20261125T032331Z_5484d26`): the 428 rebuilt pages match the manifest's sha256, ingest and embedding completed, and with the page named the evidence page is in the context for all 150 development questions.
- Pilot (`ext-finqa-pilot/20261125T033346Z_221bd51`, development questions only): the default fixed pipeline on the first 30 FinQA development questions; automatic grading marked 17 right, 7 answered wrong, 6 abstained; cost $0.032, $0.0011 per question. 30 questions taken in alphabetical order of company serve only as a cost measurement and a first look. Of the 13 not marked right, 2 were stopped by the "period coverage check", which should not apply when the page is named (fixed, `reports/testset-expansion.md` section 4), 3 have a reference whose method is arguable, and the rest misread the question or abstained where the reference expects an answer.
- **On 2026-11-25 the project lead chose plan A (whole-project cap $8.2). The development part has been run; the three holdout sets are each run once after the thresholds are confirmed** (draft in `docs/version-plan.md`; execution record in `reports/testset-expansion.md` section 8).
  - FinQA development set, 150 questions, two rounds: right 105 → 117 (0.70 → 0.78), wrong 28 → 21, abstained 17 → 12. In between, 6 general defects in the validation and calculation steps were fixed.
  - Augmentation development part, 380 rows: rewordings 283 / 300 right; of the 280 rows whose parent question had been answered right, 277 are still right. New questions 59 / 67; all 8 wrong ones are problems with the reference (screened out by rule or the question reworded, holdout part 83 → 73 questions); unanswerable 13 / 13 abstained.
  - Re-check of the net-margin questions after rewording: 24 / 24 right (`aug-recheck/20261125T203206Z_fbc6a87`).
  - FinanceBench ingest verified (`ext-financebench-check/20261125T215457Z_8607ff2`): all 69 PDFs ingested (21,622 chunks), repeat ingest added nothing, page alignment passed, embedding completed (2 hours 16 minutes, now cached), retrieval ran on the one exposed question. The holdout questions were not touched.
  - Cost: test-set expansion $1.58, about $6.86 for the whole project so far.

## Done after acceptance (`reports/v1c-after-acceptance.md`)

- Validation on/off comparison (R5.5): 15 rounds, 234 model answers; the validator changed 11, of which 9 were false blocks or false deletions (fixed) and 2 were non-verbatim quotes (rightly blocked);
  it never stopped a fabrication; on this batch of questions validation did not lower the wrong-answer rate.
- `docker compose up --build`: database + application image + migrations + smoke check, passes in CI in 42 seconds (job `compose`).
- V2 baseline (calculation development set, 11 questions, the V1 configuration unchanged): evidence in the top 10 for 6 / 11, evidence within the 30-chunk context for 9 / 11; 4 answered (2 right), 7 abstained, all giving "not allowed to calculate" as the reason.
- Two fixes: the day in a date ("December 31") is no longer checked as a number; count tables no longer inherit "millions of dollars" (parser v7, numeric tables with a unit 4,064 → 4,029 / 4,858).

## XBRL (R1.8)

- Migration 0003 `financial_facts`; `scripts/load_xbrl.py` ingests the values in the SEC company-concept files that were reported by filings in the corpus, and links them to the filing.
  V1 corpus: 1,542 facts from 70 filings (9 concepts).
- `scripts/check_xbrl_against_tables.py`: can each value be found in the tables parsed from its filing? On the development machine 1,535 / 1,542 are found;
  the other 7 are American Express's total assets printed in "billions", a form the check script does not generate. This check only shows that the number is in a table, not that the row label matches.

## Not done yet

1. V4b items 2 and 3 (awaiting a decision, see above).
2. Can be done without a decision: connection pool and thread pool (at 50 concurrent users requests queue outside the thread pool for about 0.4 s); the validator's handling of "citation points to a neighbouring chunk" (v2-f02); the final item-by-item check against the requirement list.
3. Left over from V3: the conclusion sentence of two-part questions; the definition of the quick ratio; the false abstention on v1-fb-00476; the retrieval miss on v1-fb-01028; the parser's "$493%"; structured output for citation numbers.
4. Limits that were not addressed and therefore remain: a corpus of 10 companies and 70 filings; mostly self-written questions; one person writing and grading the questions; V1-type text questions not accepted again.

## How to run

- Build the corpus: change `runs/corpus/request.json` and push to `dev` (workflow `corpus-build`, about 2 minutes).
- Full run: change `runs/full/request.json` and push to `dev`, or run `full-run` by hand on the Actions page. The request names the corpus, test set, split, configurations and label.
  The first embedding of the V1 corpus takes over an hour; afterwards the cache is used. Results are committed to the `<label>/` directory of the `ci-results` branch.
  The request may contain `retrieval_configs` (the retrieval configurations to compare), `windows` (whether to compute sentence windows) and `pipelines` (generation configurations, which cost model money).
  Do not put reranking configurations in the request again: five reranking configurations added about 50 minutes to a run.
  Only one run at a time; later pushes queue.
- Development machine (keyword retrieval only):
  `git clone --depth 1 --branch corpus-raw <repository> <directory>`, then
  `CORPUS=corpus/v1.json TESTSET=eval/testset/v1.jsonl SPLIT=dev EDGAR_CACHE=<directory> EMBEDDER=none PIPELINES="" bash scripts/run_all.sh <data directory>`.
  V0 corpus: `EMBEDDER=none PIPELINES="" FB_CLONE=<FinanceBench clone> bash scripts/run_all.sh <data directory>`.
- Rebuild the test set: `python scripts/build_testset_v1.py --financebench-jsonl <FinanceBench question file> --corpus corpus/v1.json --out eval/testset/v1.jsonl`.
- Grading: `python eval/apply_grades.py --answers <answers_*.json> --grades eval/grades/<file>.json`.
- Tests: `FRA_TEST_DATABASE_URL=postgresql://fra:fra@127.0.0.1:5432/fra python -m pytest -q`; 1 is skipped on this machine.
  PostgreSQL on the development machine is stopped by session clean-up; run `bash scripts/dev_db.sh` first.

## Facts about the environment

- Cloud workspace: outbound network reaches GitHub only; no pgvector, no Python database driver, packages cannot be installed; Actions secrets cannot be read and artifacts cannot be downloaded.
- GitHub Actions: has outbound network; `ANTHROPIC_API_KEY` and `SEC_USER_AGENT` are available.
- Model: Claude Haiku 5.5, $0.156 spent, budget about $6, see `docs/model-choice.md`.

## Settled matters

Decided (2026-11-23): run results are saved automatically to the `ci-results` branch, and milestone results get a copy on Drive; the V1 corpus uses the original EDGAR HTML filings.
