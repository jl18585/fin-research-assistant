# Stage 0 report: environment verification and the core modules that need no external data

Date: 2026-11-23. Code version: `d76f808` (committed locally only, not pushed yet, for the reason in 3.1)

## 1. Stage goals and completion status

Two things in this stage: (1) as the project requires, verify the real read, write and execute permissions of GitHub / Drive / Colab before starting work; (2) while the platforms are blocked, complete the parts of the plan that depend on neither external data nor the network.

| Acceptance condition | Result |
|---|---|
| GitHub read and write | **Fail**. The project repository does not exist, and this session cannot create a repository |
| Drive read and write | **Pass**. A text file reads back identical after writing; a binary file (git bundle) has the same size as the local one after writing, and its content was not read back for checking |
| Colab execution | **Fail**. The page is reachable, but the browser is not signed in to Google; there is no usable Colab connector |
| Minimal end to end GitHub → Colab → Drive | **Not done** (blocked by the two items above) |
| A4 acceptance: ≥20 bad answers all blocked by the validator | **Pass** (22/22), but on synthetic chunks only |
| A3 `compute` tool | implemented and tested; A3's acceptance (both orchestrations run over the test set) not started |
| Any metric on real filings | **Not measured** |

None of the plan's stages A1–A8 is complete at present. What this stage delivers is the pure-logic part of several of them.

## 2. Implementation and deliverables

| Module | Content | Part of the plan |
|---|---|---|
| `app/tools/numparse.py` | Parsing of numbers in filings: thousands separators, negatives in parentheses, $, %, thousand/million/billion (including the `$1.2B` form) | A3 |
| `app/tools/compute.py` | Whitelisted formulas (yoy_growth, share, gross_margin, difference, cagr) + restricted expression evaluation based on `ast`; every input must carry a chunk_id; everything converted to base units; Decimal arithmetic | A3 |
| `app/validation/` | `validate_answer()`: citations exist and quotes check out, numbers traceable, abstention when evidence is insufficient | A4 |
| `app/ingest/chunking.py` | Splitting by section, about 400 tokens, sentence-level overlap, never across sections; a table is one chunk and is not cut | A1 (logic only) |
| `app/ingest/dedupe.py` | File sha256; chunk-level near-duplicates (MinHash + exact Jaccard re-check + identical set of numbers) | A1 (logic only) |
| `app/retrieval/fusion.py`, `filters.py` | RRF merging; parsing company, fiscal year, quarter and form type from the question | A2 (logic only) |
| `eval/metrics.py` | Recall@k, numeric grading, accuracy, wrong-answer rate, abstention precision and recall | section 6 |
| `scripts/colab_bootstrap.sh` | Script to rebuild the Colab environment (PostgreSQL 16 + pgvector on local disk) | **never run on Colab** |
| `.github/workflows/ci.yml` | mypy + pytest, Python 3.11 / 3.13 | **never run** (no repository) |

1,718 lines of code, 874 lines of tests.

Key design choices:

- **The validator re-executes calculations.** The `result` the model gives only has to be within 0.5% of the recomputed result; numbers shown to the user are always compared with the recomputed value, not with the value the model wrote itself.
- **Scale is part of the conclusion.** "$12.5 million" cannot be supported by "$12.5 billion", nor by `12,500` in a table declared "in millions". A unit declared inside a chunk (such as "In millions, except per share amounts") is recognised and used for conversion.
- **An answer may round but may not add precision out of nothing.** The tolerance is half a unit of the answer's last digit: 7.8% in the source supports "8%" and does not support "7.83%".
- **Conclusions that fail are deleted, and the answer text is rebuilt from the surviving conclusions**, so no unverified sentence is left in an `answered` result; with `on_failure="fail"` the whole is judged failed.
- **Near-duplicate chunks across documents are not deleted, only marked as one group.** Retrieval filtered by period still needs each report's own copy; deleting would harm filtered retrieval. Only exact duplicates within the same document are deleted. Chunks with similar wording but different numbers are not duplicates.

## 3. Problems and how they were solved

### 3.1 GitHub: the project repository does not exist and cannot be created from this session (not solved, needs a decision)

- Symptom: `list_repos` returns only `jl18585/EEG_brain-to-language`; `add_repo jl18585/fin-research-assistant` returns not found / no access.
- Root cause: the session's GitHub credentials are bound to the configured repositories, the account-level API is unavailable (`api.github.com/users/...` returns "sessions are bound to their configured repositories"), and `gh`'s token is invalid. So a repository can neither be created nor pushed to.
- Handling: the code is committed in a local git repository and backed up to Drive as a git bundle. The code was not pushed to the EEG repository, which is another project.
- Status: blocked. You need to create the repository and grant access.

### 3.2 Colab: no way to execute (not solved, needs a decision)

- Symptom: there is no Colab connector; the built-in browser shows "Sign in" on opening colab.research.google.com.
- Effect: data processing, embedding and retrieval experiments cannot be run.
- Status: blocked. I cannot enter a password on your behalf; you need to sign in once in the browser panel.

### 3.3 The cloud workspace has no outbound network (partial effect)

- Symptom: pypi.org, sec.gov, huggingface.co and raw.githubusercontent.com are all unreachable; `pip install` is unavailable; there is no Docker daemon.
- Effect: filings cannot be downloaded here, nor PyMuPDF / EdgarTools / FastAPI / pgvector installed. Only the preinstalled Python 3.13, pydantic, numpy, pytest and PostgreSQL 16 (without pgvector) are available.
- Handling: this stage did only what can really be run here. PDF/HTML parsing and the database layer were not written, because even if written they could not be verified here.

### 3.4 A hole in the validator: a bare number in body text was taken as a source at any scale (fixed)

- Symptom: in the mutation test, changing "$3.1 billion" to "$31 billion" was still let through, with 20/740 escaping (2.70%).
- Root cause: the cited chunk contains "December 31, 2022". The old rule allowed "a bare number with no declared unit" to be converted by any power of 1000, so 31 supported 31 billion.
- Fix: conversion at any scale is kept only for **table** chunks without a unit caption; a bare number in body text is compared at face value only.
- Verification: the same mutation test has 0/740 escaping; two regression tests added.

### 3.5 All 5 failures in the first test round were mistakes in the test cases themselves

Quote length (a quote of 2 tokens should have been rejected), samples too short in the chunking tests (3 cases), and a self-contradictory expectation about 0 in numeric grading. After checking each, the tests were changed and the code under test was not.

## 4. Actual metrics

Run conditions: cloud sandbox, Python 3.13.18, 2 vCPU, 7 GB memory, pydantic 2.13.5, numpy 2.5.3. Evidence: `reports/evidence/stage0_pytest.txt`.

| Metric | Definition | Target | Actual | Sample |
|---|---|---|---|---|
| Tests passing | pytest | all | 163 / 163 | 7 test files |
| Type check | mypy (non-strict) | no errors | 0 errors | 18 source files |
| Bad answers blocked | the expected issue code is reported and the offending text does not appear in the returned answer | all 20 blocked | 22 / 22 | synthetic chunks, hand-written cases |
| Good answers wrongly blocked | a legitimate answer is rewritten, loses a conclusion or becomes an abstention | 0 | 0 / 12 | synthetic chunks, hand-written cases |
| Escape rate for a single tampered number | one number in a legitimate answer is changed (one digit changed, scale word swapped, decimal point moved) and the answer is still returned as is | ≤ 5% (set by me) | 0 / 740 (20 / 740 before the fix) | 12 synthetic good answers × 20 random seeds |
| Expression injection rejected | 22 kinds of non-arithmetic expression (import, attribute access, lambda, comparison and so on) | all rejected | 22 / 22 | hand-written cases |
| Near-duplicate detection time | 4,500 chunks of 350 words | not set | 4.3 s, 500/500 exact duplicates found | random text |
| Chunking time | 2,000 paragraphs → 680 chunks | not set | 0.30 s, maximum 480 tokens | synthetic text |
| Recall@k, answer accuracy, citation support rate, wrong-answer rate, latency, cost | — | — | **not measured** | no corpus |

What these figures show and do not show:

- The validator's three checks work as designed on constructed input, and scale errors and fabricated citations are stopped.
- **The sample for every validation metric is 4 synthetic chunks of 2 fictitious companies and answers I wrote myself.** They cannot represent real model output: the wording of real answers, the position of unit captions in real tables and the density of numbers in real filings will all differ. In particular the "good answers wrongly blocked 0/12" has almost no value for extrapolation; the real false-block rate can only be measured at A5.
- "The number appears in the cited chunk" is a necessary condition, not proof of support: any chunk containing 12 "supports" a 12 in the answer. Support at the level of meaning has to be measured by A5's citation support rate.
- Token counting uses a regex approximation, not a real tokenizer. "About 400 tokens" needs checking again once the embedding model's tokenizer is connected.

## 5. Verification and reproduction

```bash
pip install pydantic numpy pytest mypy
python -m pytest -q                                   # 163 passed
python -m pytest tests/test_validation_mutation.py -s # prints the mutation escape rate
python -m mypy app eval --ignore-missing-imports
```

To restore the code from the Drive backup: `git clone fin-research-assistant-2026-11-23.bundle fin-research-assistant` (the bundle contains the commit this report is in).

Test coverage: compute (formulas, units, rejection conditions, evaluator safety), number parsing, the validator (good answers, bad answers, coverage abstention, quote matching, scale), chunking, deduplication, RRF, query parsing, metrics. Not covered: any I/O, database, network or model call, because that code does not exist yet.

## 6. Open issues and risks

| Issue | Effect | When to handle |
|---|---|---|
| No GitHub repository | the code exists only as local commits and a Drive backup; CI cannot run | needs a decision |
| No way to execute on Colab | none of the data and experiment work from A1 on can proceed | needs a decision |
| Corpus companies not chosen | FinanceBench's distribution of companies and questions is needed and cannot be downloaded here | A1 |
| HTML sectioning and PDF parsing not implemented | problems of real filings such as repeated tables of contents and cross-references can only be solved against real files | A1 |
| A table's unit caption is often on a separate line above the table | if parsing does not merge it into the table chunk, the validator falls back to the weaker "any scale" rule | handled during A1 parsing, storing `unit_scale` on the chunk |
| The number check is strict on small integers | "3 risks" in an answer is rejected if the chunk has no 3. At present only numbers that appear in the question, Item/Note numbers, form names and the like are exempt | adjusted after A5 measures the false-block rate on real output |
| A company name containing digits (3M) is read as 3 million | `ignore_terms` is provided, and the corpus company names need to be passed in at the call site | when A3 is wired up |
| Period coverage is judged by "the report's fiscal year, or a report within the following two years whose text mentions that year" | an approximation for the comparison periods of a 10-Q | A5 |
| `colab_bootstrap.sh` and `ci.yml` not run | may contain errors | on the first run on Colab / GitHub |
| SEC requires requests to carry a User-Agent with contact details | I will not fill in an email address for you | needs a decision |
| Which model for generation and the Agent | involves cost | needs a decision, before A3 |

## 7. Next stage: A1 data ingestion

Goal: choose 8–10 companies, download and parse about 60–80 filings, ingest them, and complete the three acceptance items of A1 in the plan.

Depends on: a GitHub repository, a way to execute on Colab, contact details for the SEC User-Agent.

Actions:

1. Push the existing code and confirm that CI passes on 3.11 / 3.13.
2. Run `colab_bootstrap.sh` on Colab and complete the minimal end-to-end check GitHub → Colab → Drive.
3. Count the questions per company in the FinanceBench open sample and choose companies; sample a few questions to check whether page numbers start from 0 or from 1.
4. Download script, PDF parsing (choose between PyMuPDF and Docling after comparing them on table pages), HTML sectioning, tables converted to Markdown with the unit caption merged in.
5. Database schema and ingest; repeat-ingest test; hand check of a 30-chunk sample.

The matters needing a decision are in the conversation.

## Addendum (evening of 2026-11-23)

- The project lead has created the repository `jl18585/fin-research-assistant`. `main` has been pushed up to `5c85745`.
- CI passed on its first run: GitHub Actions run 45297265411, both the Python 3.11 and the 3.13 job succeeded. The two statements above, "`ci.yml` never run" and "GitHub read and write: fail", therefore no longer hold.
- The state of Colab and of the cloud workspace's outbound network is unchanged.
