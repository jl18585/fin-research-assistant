# Financial Research Assistant

Question answering over public 10-K / 10-Q filings where every conclusion cites its source
passage, every number is either in the source or the output of an auditable calculation, and
the system abstains when the evidence is not there.

Plan: `project-a-financial-research-assistant.md`. Requirements and their status: `docs/requirements.md`. Version plan: `docs/version-plan.md`. Where things stand: `docs/STATUS.md`.

## Status

V0 to V3 are delivered; V4 (service, load and fault testing, deployment) is next. Each version has an acceptance
report in `reports/` with what was measured and how. Current state and how to pick up: `docs/STATUS.md`.

| Version | Scope | Result |
|---|---|---|
| V0 | parse, chunk, retrieve, answer, validate on 4 filings | accepted (`reports/v0-acceptance.md`) |
| V1 | fact questions over 70 EDGAR filings, citations, abstention | 7 of 8 thresholds met; wrong-answer rate 0.111 against 0.10 (`reports/v1-acceptance.md`) |
| V2 | calculations by a restricted tool, inputs traced to cited chunks | all 6 thresholds met (`reports/v2-acceptance.md`) |
| V3 | questions that need several filings; fixed pipeline against a LangGraph agent | 4 of 5 thresholds met; the agent falls 0.13 short on V2's fact questions (`reports/v3-acceptance.md`) |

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

## Run the tests

```bash
pip install pydantic numpy pytest pdfplumber
python -m pytest -q                                   # unit tests
bash scripts/dev_db.sh reset                          # local PostgreSQL 16, role/database "fra"
FRA_TEST_DATABASE_URL=postgresql://fra:fra@127.0.0.1:5432/fra python -m pytest -q   # + integration tests
```

## Run V0 on the real filings

The full run (pgvector, embeddings, EDGAR, model calls) is the `full-run` GitHub Actions workflow; results
are committed to the `ci-results` branch. Locally, with PostgreSQL + pgvector and network access:

```bash
pip install pydantic numpy "psycopg[binary]" pdfplumber fastembed beautifulsoup4 lxml
SEC_USER_AGENT="Name email" bash scripts/run_all.sh /path/to/data        # ANTHROPIC_API_KEY optional
```

Keyword retrieval only, no network beyond a local FinanceBench clone:

```bash
git clone --filter=blob:none --no-checkout https://github.com/patronus-ai/financebench /path/to/financebench
EMBEDDER=none PIPELINES="" FB_CLONE=/path/to/financebench bash scripts/run_all.sh /path/to/data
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
