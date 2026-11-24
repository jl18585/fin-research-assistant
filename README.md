# Financial Research Assistant

Question answering over public 10-K / 10-Q filings where every conclusion cites its source
passage, every number is either in the source or the output of an auditable calculation, and
the system abstains when the evidence is not there.

Plan: `project-a-financial-research-assistant.md`. Requirements and their status: `docs/requirements.md`. Version plan: `docs/version-plan.md`. Where things stand: `docs/STATUS.md`.

## Status

| Area | State |
|---|---|
| Ingest: PDF and EDGAR HTML parsing (tables with column heads and unit captions), chunking, PostgreSQL | runs on 4 real filings (3 10-K PDFs, 1 10-Q HTML; 1294 chunks). Table checks on three samples of 10: 1 / 0 / 0 split tables, 0 / 2 / 1 wrong unit attributions |
| Retrieval: full-text, pgvector (bge-small-en-v1.5), RRF hybrid, company / year filters | measured on 15 questions: Recall@10 = 11 / 12 / 12 of 15 (keyword / vector / hybrid). Too few questions to rank the methods |
| Fixed pipeline (retrieve, one Claude Haiku 5.5 call, validate), end-to-end eval | three runs on the 20-question development set, every answer graded by hand: 9-11 of 15 answerable questions correct (table lookups 6-7 of 7, fact questions 3-4 of 8), 5 of 5 unanswerable questions refused. Retrieval is what limits the fact questions |
| Output validation | ran on 42 real model answers: no fabricated quote or number appeared, so its blocking was not exercised; 4 answers were blocked wrongly because of how the model wrote chunk ids (fixed) |
| `compute` tool | implemented, unit-tested; not yet called by a model |
| Agent orchestration, service, load and fault testing, deployment | not started |

Reports with what was measured and how: `reports/`. Twenty development questions do not support a claim
about overall accuracy.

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
