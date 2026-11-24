# Financial Research Assistant

Question answering over public 10-K / 10-Q filings where every conclusion cites its source
passage, every number is either in the source or the output of an auditable calculation, and
the system abstains when the evidence is not there.

Plan: `project-a-financial-research-assistant.md`. Requirements and their status: `docs/requirements.md`. Version plan: `docs/version-plan.md`. Where things stand: `docs/STATUS.md`.

## Status

| Area | State |
|---|---|
| PDF parsing (pages, tables with column heads and unit captions), chunking, ingest into PostgreSQL | runs on 3 real 10-K filings (571 pages, 1162 chunks); 1 of 10 sampled tables was split, so the table check is not passed yet |
| Keyword retrieval (PostgreSQL full-text search, company / year filters) | measured: Recall@10 = 0.60 on 15 questions (baseline, not BM25) |
| `compute` tool, output validation | implemented, unit-tested on synthetic data; not yet run on model output |
| Vector and hybrid retrieval, answer generation, orchestration, service | not started (pgvector migration is in place and applied in CI) |

Reports with what was measured and how: `reports/`. Twenty development questions do not support a claim
about overall accuracy.

## Run the tests

```bash
pip install pydantic numpy pytest pdfplumber
python -m pytest -q                                   # unit tests
bash scripts/dev_db.sh reset                          # local PostgreSQL 16, role/database "fra"
FRA_TEST_DATABASE_URL=postgresql://fra:fra@127.0.0.1:5432/fra python -m pytest -q   # + integration tests
```

## Run V0 (offline part) on the real filings

```bash
git clone --filter=blob:none --no-checkout https://github.com/patronus-ai/financebench /path/to/financebench
bash scripts/run_v0_offline.sh /path/to/data --financebench /path/to/financebench
```

## Layout

```
app/tools/        compute.py, numparse.py
app/validation/   validator.py (entry point), citations.py, numbers.py, abstain.py, schema.py
app/ingest/       pdf_parser.py, tables.py, chunking.py, dedupe.py, pipeline.py
app/db/           client.py (psycopg / psql backends), migrate.py, migrations/*.sql
app/retrieval/    keyword.py (full-text search), fusion.py (RRF), filters.py (query parsing)
corpus/           v0.json (documents, sources, sha256)
eval/             metrics.py, run_retrieval_eval.py, testset/v0.jsonl
scripts/          run_v0_offline.sh, fetch_corpus.py, ingest_corpus.py, check_page_alignment.py,
                  sample_tables.py, dev_db.sh, colab_bootstrap.sh (not yet run on Colab)
reports/          stage reports and evidence
```

## Data and licences

Filings are public SEC documents. The three V0 PDFs and eight of the twenty V0 questions come from
the FinanceBench open-source sample (https://github.com/patronus-ai/financebench, commit pinned in
`corpus/v0.json`). The project plan records that sample as non-commercial use only; the repository
at the pinned commit carries no licence file, so confirm against the dataset card before any
redistribution. PDFs are not stored in this repository.
