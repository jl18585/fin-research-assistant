# V0b delivery report: the HTML path, vector and hybrid retrieval, the fixed pipeline; generation blocked

Date: 2026-11-23 (US Eastern). Code of the measured run: branch `dev`, `6117b43` (complete run 3 on GitHub Actions).
This report follows `v0a-offline-ingest-and-keyword-retrieval.md` and covers only what changed.

**V0 is still not accepted.** Everything up to retrieval now runs with one command in a clean environment; generation, validation and answer evaluation produced no results at all,
because the `ANTHROPIC_API_KEY` in the repository is not a valid key (the API returns 401).

## 1. Goal and scope

Finish what was left of V0: the 4th filing (a 10-Q HTML from EDGAR), vector retrieval and RRF hybrid retrieval, the fixed pipeline connected to the validator,
and 20 questions run with Claude Haiku 5.5. The first three are done and measured; for the fourth the code is done, the tests pass and the real run failed.

## 2. Completion status and deliverables

| V0 acceptance item | Previous version | Now | Notes |
|---|---|---|---|
| V0-1 one command in a fresh environment | partial | partial | `scripts/run_v0.sh` runs download, parsing, ingest, embedding and retrieval evaluation from an empty database on a fresh Actions runner. The generation step is invoked, but the calls are refused |
| V0-2 4 filings ingested | 3 / 4 | **pass** | 4 / 4, 0 parse failures. The 4th is AMD's 10-Q for the first quarter of 2023, downloaded from EDGAR |
| V0-3 table spot check | fail | **pass (third sample)** | the course of the three samples is in 4.1; the last one must not be read alone |
| V0-4 page alignment | pass | pass | 23 / 23, reproduced in the Actions environment |
| V0-5 repeat ingest | pass | pass | 4 filings, 1294 chunks, nothing added on the second pass |
| V0-6 results traceable | partial | partial | new: the embedding model and its version, and the versions of the dependency packages, are written to `run.json`. The model-version field is still empty |
| V0-7 every answer passes the validator | not started | implemented, not verified | the pipeline has no return path that bypasses the validator, and there are tests; no real model output has gone through it |
| V0-8 metrics | partial | partial | Recall for three retrieval methods × with and without filters is measured. Accuracy, abstention rate, tokens: not measured |
| V0-9 20 questions checked one by one | partial | partial | the questions retrieval missed have been attributed. Answers: nothing to check |

Deliverables:

- Code: `app/ingest/html_parser.py`, `edgar.py`; `app/retrieval/embedder.py`, `vector.py`, `search.py`;
  `app/llm/client.py`; `app/orchestration/fixed_pipeline.py`; `eval/run_eval.py`, `configs.py`, `common.py`;
  `scripts/run_v0.sh` (replaces `run_v0_offline.sh`); `.github/workflows/v0.yml`.
- Corpus `corpus/v0.json` raised to v0.2: 4 filings, the 10-Q's source address and sha256 pinned.
- Run results: the repository's `ci-results` branch, `v0/20261124T020937Z_6117b43/`; Drive `results/v0_ci_runs_20261124.tar.gz`
  (sha256 `8acb3a26…f5e7fa`, containing runs 1 and 3).
- Model-choice record: `docs/model-choice.md`.
- 230 tests (195 in the previous version). On this machine 229 pass and 1 is skipped (the vector-retrieval test; this machine has no pgvector); in CI that test runs on pgvector.

## 3. Implementation and key choices

**The run environment moves to GitHub Actions.** The development machine's outbound network still reaches GitHub only. Actions has outbound network, can install pgvector and the embedding model,
and can reach EDGAR and the model API. Pushing a change to `runs/v0/request.json` on `dev` triggers one complete run, and it can also be run by hand on the Actions page.
Results are committed to the `ci-results` branch, because Actions artifacts cannot be downloaded from the development machine.

**HTML parsing.** There are no page numbers; a chunk is located by "section + chunk number". Item numbers repeat between Part I and Part II of a 10-Q, so the section is written as
"Part II, Item 1A. RISK FACTORS". Tables go through the same cell-merging logic as PDFs. EDGAR uses `<table>` for layout (bullets, cover-page checkboxes),
and a table with no numbers and no more than two columns is treated as body text.

**Vector retrieval.** bge-small-en-v1.5, 384 dimensions, run on CPU through fastembed; pgvector's HNSW index, cosine distance.
Queries get the retrieval prefix BGE prescribes. Input beyond 512 tokens is truncated by the model, so only the start of a long table is embedded.

**Hybrid retrieval.** The top 50 from keyword and from vector, merged by RRF (constant 60), top 10 taken.

**Fallback for the fiscal-year filter.** When the company + fiscal-year filter returns nothing, the fiscal year is dropped and the search repeated once, keeping company and form type.
"Whether the period is really covered by the evidence" is left to the validator. The validator's period check was relaxed by one rule accordingly: a report may cover the next fiscal year,
provided the chunk mentions that year (the FY2022 10-K discussing production plans for 2023). Years further out are still judged as lacking evidence.

**Fixed pipeline.** Parse the question → retrieve → one model call → validate → return. Main points:

- The validator recognises only the chunks shown to the model in this one call. If the model cites any other chunk number, it is treated as "chunk does not exist".
- When the model's reply is not JSON it is retried once; if it still is not, `failed` is returned and no half-finished output.
- When retrieval is empty the pipeline abstains directly, without calling the model.
- V0 does no calculation: the prompt requires numbers to be copied from the source text, and questions that need arithmetic to answer are abstained on.

**Model client.** It calls the Messages API directly with the standard library; no SDK was brought in. Haiku 5.5 does not accept non-default sampling parameters, so temperature is not sent;
the answer is read from the content block with `type == "text"`, because the first block may be thinking. 429, 529, 5xx and timeouts are retried with backoff,
other 4xx are not retried. The evaluation script aborts the whole round at once on a "request refused" kind of error.

## 4. Problems and how they were solved

### 4.1 Table spot check: three samples

Each time the seed was fixed before looking at the result; after the defects found were fixed, a new seed was drawn afresh and the old sample was not reused.

| Sample | Parser version | Not cut apart | Unit status correct | Problems found |
|---|---|---|---|---|
| Seed 7 (previous report) | 3 | 9 / 10 | 10 / 10 | one table split in two by a gap |
| Seed 11 | 4 | 10 / 10 | 8 / 10 | see below |
| Seed 23 | 5 | 10 / 10 | 9 / 10 | see below |

Definition of "unit status correct": a table that needs a unit carries the correct one, and a table that needs no unit (percentage tables and the like) has not been given one.

The two errors of seed 11:

- Boeing's table of restricted stock unit counts on page 106 (values of two to four million) inherited the section's default unit "millions".
  Root cause: the threshold that prevents inheritance was set at ten million, too high. Changed to one million: in millions of dollars that would be a trillion dollars, which cannot be an amount.
- AmEx's table on page 114, whose two columns have different units ("thousands" and "millions"), written in the column headers. The headers were not reconstructed and the whole table was labelled "millions".
  Root cause: the headers sit right under a sentence of body text with very small line spacing and were merged into that paragraph. Changed: a new paragraph starts when the previous line ends with a full stop or colon and the next line starts 60pt or more further right.

The one error of seed 23: AMD's table of valuation assumptions on page 83 (volatility, interest rate, expected term) needs no unit, yet picked up
"(In millions except share price)" from the top of the page. Root cause: the table contains non-percentage numbers such as "3.00", and the program decided it needs a unit. Not fixed.

So the conclusion is: the condition of V0-3 is satisfied on the third sample, but each of the three samples drew a new kind of error, and 4 of the 30 tables in all had a problem.
By the acceptance definition the error rate of table parsing is not zero, and there is no evidence of convergence.

### 4.2 A correction to the previous report

Section 7 of the V0a report says "a '—' is lost in one table on AMD's page 78". On re-checking, the PDF's text layer has no character at that position in the first place;
the parser did not lose it. Marked in that report.

### 4.3 Hybrid retrieval pushed evidence that vector retrieval ranked first out of the top 10

- Symptom: for v0-f06 (Boeing's major litigation) the evidence ranks 1st in vector retrieval and is not in the top 20 of hybrid retrieval.
- Root cause: keyword retrieval joins terms with OR, and once filtered to one company almost every chunk matches, so most of the vector top 50 also appear in the keyword top 50.
  Under RRF, a chunk ranked around 50th in both lists scores 2/110 ≈ 0.018, higher than a chunk ranked 1st in only one list (1/61 ≈ 0.016).
  The evidence for this question did not make the top 50 of the keyword list.
- Tried: two configurations were added (`hybrid-rrf10`: constant changed to 10; `hybrid-c20`: only the top 20 from each list), **not run yet**.
- Status: not solved.

### 4.4 All model calls refused

- Symptom: in run 1 all 19 calls returned HTTP 401 `invalid x-api-key` (question 20 had empty retrieval and made no call). Run 2 aborted after call 1.
- Investigation: the workflow prints only the shape of the key, not its content. Result: length 31, does not start with `sk-ant-`, no whitespace or quotes at either end, no whitespace inside.
  Anthropic API keys start with `sk-ant-` and are far longer than 31.
- Conclusion: what is stored in the secret is not an Anthropic API key. This is not something code can fix.
- Cost: 0. Refused requests are not billed.
- Changed along the way: the client strips whitespace and quotes from both ends of the key; the evaluation script stops at once on this kind of error.

### 4.5 Two problems of the workflow itself

- The results of run 2 were not published: when the script exited early, the workflow took the last line of the log (a `}`) for the results directory. Changed to recognise only a line starting with `done:`, and to publish as usual on failure. That run's result files were not kept; the log is in Actions.
- Embedding 1294 chunks took 483 seconds, most of a run. Not dealt with.
- The regular CI was red for 4 consecutive commits from `b152b5b` to `c6f9dfc`: the HTML parser's tests need `beautifulsoup4`, which CI did not install.
  During this time I was watching only `v0-run` and not CI, and found out only after writing the report. It passes after `9f05d2e` added the dependency. The `6117b43` used for the measured run is among these 4 commits:
  its `v0-run` succeeded, and what failed was only the few unit tests that need bs4.

## 5. Actual metrics

Run conditions: GitHub Actions `ubuntu-latest`, Python 3.11.18, pdfplumber 0.11.11, psycopg 3.3.9, fastembed 0.9.1,
onnxruntime 1.32.0, database image `pgvector/pgvector:pg16`. Code `6117b43`, no uncommitted changes. Corpus v0.2.

**Ingest**

| Filing | Pages | Chunks | Table chunks | Numeric tables with a unit / numeric tables | Time (s) |
|---|---|---|---|---|---|
| AMD 10-K FY2022 (PDF) | 121 | 281 | 61 | 53 / 56 | 33.9 |
| American Express 10-K FY2022 (PDF) | 260 | 506 | 108 | 91 / 100 | 64.7 |
| Boeing 10-K FY2022 (PDF) | 190 | 371 | 103 | 95 / 103 | 40.8 |
| AMD 10-Q 2023Q1 (HTML) | none | 136 | 32 | 27 / 29 | 0.5 |
| Total | | 1294 | 304 | 266 / 288 | |

Check of the 10-Q: the section sequence is Items 1–4 of Part I and Items 1, 1A, 2 and 6 of Part II. In the 2022-12-31 column of the balance sheet
I checked 8 numbers (cash 4,835, short-term investments 1,020, receivables 4,126, inventories 3,771, total current assets 15,019, property and equipment 1,513,
lease right-of-use assets 460, goodwill 24,177), and all agree with the numbers parsed from the same company's 10-K PDF. Beyond that, tables were not checked one by one.

**Retrieval**, `eval/testset/v0.jsonl`, 15 answerable questions (8 fact, 7 reading a figure from a table). The numbers are questions hit.

| Configuration | Recall@5 | Recall@10 | Recall@20 | Fact questions @10 | Table questions @10 | Median latency |
|---|---|---|---|---|---|---|
| Keyword, no filter | 7 | 10 | 10 | 4 / 8 | 6 / 7 | 7 ms |
| Keyword, filtered | 10 | 11 | 13 | 4 / 8 | 7 / 7 | 5 ms |
| Vector, no filter | 8 | 11 | 13 | 4 / 8 | 7 / 7 | 60 ms |
| Vector, filtered | 10 | **12** | 13 | 5 / 8 | 7 / 7 | 23 ms |
| Hybrid, no filter | 11 | 11 | 12 | 4 / 8 | 7 / 7 | 48 ms |
| Hybrid, filtered | 10 | **12** | 12 | 5 / 8 | 7 / 7 | 60 ms |

The row "Keyword, filtered" is the current configuration (no length normalisation, with the fiscal-year fallback), not the row in the V0a report.
V0a's two baseline configurations were also run in this run, giving 10 / 15 and 9 / 15, the latter agreeing with the V0a report.

How to read this table:

- Target: none; V0-8 is measurement only.
- Reading figures from tables is no longer a problem: every configuration except unfiltered keyword retrieval scores 7 / 7.
- Fact questions are the weak spot: 5 / 8 at best. Three questions do not make the top 10 under hybrid retrieval:
  v0-f03 (customer concentration, vector rank 14, keyword none), v0-f05 (AmEx's operating regions, vector none, keyword rank 13), v0-f06 (see 4.3).
- Vector and hybrid are both 12 / 15, keyword 11 / 15. A difference of 1 question is not evidence that "vector is better". 15 questions cannot separate these three methods.
- Filtering helps keyword retrieval most (@5 from 7 to 10, @20 from 10 to 13), vector retrieval next (@5 from 8 to 10), and has essentially no effect on hybrid retrieval.
- The problem in V0a of filtering giving zero results for v0-f08 disappears with the fallback (all three methods rank it 1st or 2nd).

Latency is the retrieval time for a single question. For vector and hybrid it includes computing the question's vector on CPU.

**Generation and answers**: not measured. There are no data for answer accuracy, abstention rate, citation support rate, or tokens and cost per question. Model spend $0.

## 6. Verification and reproduction

Run `v0-run` on the Actions page, or:

```bash
# Needs: an empty PostgreSQL 16 + pgvector database, outbound network, SEC_USER_AGENT, optionally ANTHROPIC_API_KEY
pip install pydantic numpy "psycopg[binary]" pdfplumber fastembed beautifulsoup4 lxml
FRA_DATABASE_URL=postgresql://... SEC_USER_AGENT="name email" bash scripts/run_v0.sh /path/to/data
```

Without pgvector or outbound network: `EMBEDDER=none PIPELINES="" FB_CLONE=<FinanceBench clone> bash scripts/run_v0.sh <directory>`,
which runs keyword retrieval only and records the 10-Q as `missing`.

Tests: `FRA_TEST_DATABASE_URL=... python -m pytest -q`.

## 7. Limits and next steps

**Code changed after the report and not rerun on real data**

- HTML parser version 2: removes the spaces caused by adjacent `<span>` elements, as in "(1,593 )" and "15 %". Tested on synthetic samples only.
- The two configurations `hybrid-rrf10` and `hybrid-c20`.

**Not verified**

- The fixed pipeline, the validator and the answer-evaluation script: tested only with a scripted fake model. The validator's false-block rate on real model output is still unknown.
- HTML parsing has been run on one 10-Q only. Header rows stay inside the table and are not promoted to Markdown headers.
- The automatic grading in `eval/run_eval.py` (table questions, unanswerable questions) has not been used on real answers.

**Known defects**

1. The RRF degradation in hybrid retrieval (4.3).
2. A numeric table that needs no unit picks one up from the page text (4.1, seed 23).
3. Embedding is slow and recomputed on every run.
4. The model API cannot set the temperature, so the answers of a single run are not fully reproducible.

**Next**

1. Once the key is fixed, run the 20 questions, check them by hand one by one, complete V0-7, V0-8 and V0-9, and give V0's acceptance conclusion.
2. Measure the two RRF variants in the same run.
3. After V0 acceptance move on to V1: expand the corpus to 8–10 companies and build a holdout test set. 15 questions can no longer separate retrieval methods, which is the direct reason to enlarge the test set.

**For the project lead to handle**

- `ANTHROPIC_API_KEY` under the repository's Settings → Secrets and variables → Actions needs to be replaced with a valid Anthropic API key
  (created in the Anthropic Console, starting with `sk-ant-`). Tell me once it is replaced, or run `v0-run` by hand on the Actions page.

## 8. Addition: run 5 (late on 2026-11-23, code `e302a2d`)

Results on the `ci-results` branch, `v0/20261124T024444Z_e302a2d/`.

**The key is still refused.** After the project lead replaced the key and ran again, the API still returns 401. The shape of the `ANTHROPIC_API_KEY` the workflow reads is exactly as before:
length 31, not starting with `sk-ant-`. That is, the value of the secret the workflow reads is not an Anthropic API key. The generation step still has no results; spend $0.
The workflow now checks the key first with one tiny call (a result in about 10 seconds); when it is refused, it still runs and publishes the parts that need no model, and marks the job red at the end.

**The two items in section 7 that were "changed but not rerun" have now both been run on real data.**

The two hybrid-retrieval variants (the same test set, 15 answerable questions, questions hit):

| Configuration | Recall@5 | Recall@10 | Recall@20 | Fact questions @10 | Rank of v0-f06's evidence |
|---|---|---|---|---|---|
| Vector, filtered | 10 | 12 | 13 | 5 / 8 | 1 |
| Hybrid, RRF constant 60, 50 per list (original configuration) | 10 | 12 | 12 | 5 / 8 | outside the top 20 |
| Hybrid, RRF constant 10 (`hybrid-rrf10`) | 11 | 13 | 13 | 6 / 8 | 9 |
| Hybrid, only 20 per list (`hybrid-c20`) | 9 | 13 | 13 | 6 / 8 | 7 |

Both variants bring v0-f06 back, which agrees with the root-cause analysis in 4.3. For the other 14 questions, whether they make the top 10 does not change across the three hybrid configurations.
So this is the repair of "one question caused by one known mechanism", not a statistical conclusion of 13 against 12. The generation run switches to `hybrid-rrf10`
(configuration name `fixed-hybridrrf10-haiku55`); this choice was made on the development set and has to be confirmed again on V1's holdout test set.
The two fact questions that still do not make the top 10: v0-f03 (customer concentration), v0-f05 (AmEx's operating regions).

HTML parser version 2 run on the real 10-Q: 136 chunks, numeric tables with a unit 27 / 29, the same as version 1;
the exported sample no longer has the space before the parenthesis as in "(1,593 )", and "15% equity interest" is written normally.

Embedding took 231 seconds this time (483 seconds last time), with the same code and data. The difference comes from the runner, not from a change.
