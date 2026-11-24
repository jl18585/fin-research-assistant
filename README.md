# Financial Research Assistant

Question answering over public 10-K / 10-Q filings where every conclusion cites its source
passage, every number is either in the source or the output of an auditable calculation, and
the system abstains when the evidence is not there.

Plan: `project-a-financial-research-assistant.md`. Requirements and their status: `docs/requirements.md`. Version plan: `docs/version-plan.md`. Where things stand: `docs/STATUS.md`.

## Status

| Area | State |
|---|---|
| `compute` tool (whitelisted formulas, restricted expression evaluator, unit handling) | implemented, unit-tested |
| Output validation (citations / numbers / abstention) | implemented, unit-tested on synthetic chunks |
| Chunking, de-duplication, RRF fusion, query filters, metric definitions | implemented, unit-tested |
| Data download, PDF/HTML parsing, database, retrieval, orchestration, service | not started |
| Any measurement on real filings | none yet |

CI (mypy + pytest on Python 3.11 and 3.13) passes. Nothing in this repository has been run against real filings yet. See `reports/` for what was
measured and how.

## Run the tests

```bash
pip install pydantic numpy pytest
python -m pytest -q
```

## Layout

```
app/tools/        compute.py, numparse.py
app/validation/   validator.py (entry point), citations.py, numbers.py, abstain.py, schema.py
app/ingest/       chunking.py, dedupe.py
app/retrieval/    fusion.py (RRF), filters.py (query parsing)
eval/             metrics.py
scripts/          colab_bootstrap.sh (not yet run on Colab)
reports/          stage reports and evidence
```

## Data and licences

Test questions will partly come from the FinanceBench open-source sample (non-commercial
licence); source and licence will be recorded here when the data is added.
