# V1b progress record: the EDGAR corpus, the work on retrieval, and the first end-to-end results on the development set

Date: 2026-11-24 (UTC). The runs used code up to `d050d4a`; the fix for aircraft model numbers is in the commit after it. This is a record of V1 in progress, not an acceptance report: **the holdout set has not been run**, and every figure below comes from the development set.
V1's scope and thresholds are in `docs/version-plan.md` and were not changed in this round.

## 1. Goal and scope

On 2026-11-23 the project lead decided that the V1 corpus switches to the original EDGAR HTML filings. This round has three questions to answer:

1. can the 70 HTML filings be ingested cleanly;
2. on 70 filings, can retrieval get the evidence into the context (the threshold of V1-1 is holdout Recall@10 ≥ 0.80);
3. what is the end-to-end level on the development set.

Not in this round's scope: the holdout run, questions that need calculation (left to V2), the service layer.

## 2. Completion status and deliverables

| Item | Status |
|---|---|
| V1 corpus: 10 companies × (3 10-Ks + 4 10-Qs) = 70 EDGAR HTML filings (`corpus/v1.json`, originals on the `corpus-raw` branch) | Verified: all ingested, 16,006 chunks, 0 failures |
| HTML parser v4 → v6: tables with titles, header and footer clean-up, zero-width characters, inline tags no longer split words, the stock-performance table does not inherit a unit | Implemented, with tests; one 30-chunk spot check during development |
| XBRL values ingested (R1.8) and the check "can the value be found in the parsed tables" | Verified: 1,542 facts, 1,535 found |
| V1 test set: 38 fact + 30 unanswerable questions, development set 32 / holdout set 36; 17 calculation questions stored separately | Done; holdout set not run |
| Retrieval: BM25, scoping by report, cross-encoder reranking, sentence-window vectors, query rewriting by the model | All implemented and measured on the development set; two of them adopted (see section 3) |
| Development set end to end: 5 configurations, 11 rounds in all, graded by hand question by question | Done (the only grader is Claude) |
| Validator: one false block by the period-coverage rule | Fixed, 0 false blocks afterwards |
| The full-pipeline script and workflow are no longer tied to V0 (corpus, test set, split and configuration all come from the request file) | Verified (7 runs) |

Result files: 7 directories under `v1/` on the `ci-results` branch (`…_ed0f41b` to `…_d050d4a`); grades in `eval/grades/v1_*.json`.

## 3. Implementation and key choices

**The retrieval configuration adopted**: `hybrid-bm25-rrf10-report-x`

- BM25 (term frequency and inverse document frequency computed in SQL over the filtered chunks) + vectors (bge-small-en-v1.5), fused by RRF with constant 10.
- **Scoping by report**: first determine which filings the question is about, then search within them. A question about a fiscal year → that year's annual report; a question about a quarter → that quarter's quarterly report;
  a year whose annual report is not out yet → that year's quarterly reports plus the previous year's annual report; no year given → all of the company's filings.
- **Query rewriting by the model**: before retrieval Haiku 5.5 writes 3 more queries for the question (the wording a filing would use, the name of the statement or note where the answer is, a sentence that "looks like the answer"),
  each query is searched once, and all the rankings are fused together. The model sees only the question, not the corpus; the company and period filters still come from the question itself only.
- Generation uses a 30-chunk context.

**Not adopted**

- Cross-encoder reranking (4 models): none beat the first stage, at 8–47 s per question on a two-core machine.
- Sentence-window vectors (56,000 windows): no change in the top 10, and embedding takes 46 minutes; the code and migration are kept, off by default.
- A 10-chunk context: 1–2 fewer questions right than with 30 chunks, at 45% of the cost of 30 chunks.

**Two decisions about the test set**

- 55 FinanceBench questions fall inside the corpus; 17 of them need calculation and, as originally planned, do not go into V1. The rules are written in `eval/testset/v1_calc_labels.json`,
  and the decisions were made before any run on the holdout set.
- A retrieval hit has a second definition, "answer key" (the chunk contains the key strings of the answer), written for the development set only and reported alongside the original definition, "evidence text". The reason is in section 4, problem 3.

## 4. Problems and how they were solved

**Problem 1: retrieval almost stopped working on 70 filings.** In the first measurement, on the 17 fact questions of the development set, the evidence ranked in the top 10 for: `ts_rank` 5 questions, vector 4, hybrid 6.

- My first judgement was "`ts_rank` has no inverse document frequency"; I added BM25 and gained only 1 question. **That judgement was wrong**; it was not the main cause.
- The causes found by looking at the rankings question by question, and the effect of each (Recall@10 by the "evidence text" definition, denominator 17):

| Cause | What was done | Effect |
|---|---|---|
| One fiscal year hits the annual report and three quarterly reports at once, and every statement has near copies | scoping by report | BM25: 6 → 9; hybrid: 6 → 8 |
| HTML tables have no title, and "consolidated balance sheets" lands in a scrap chunk between two tables | the parser merges the title line above a table into the table chunk | measured together with the previous item, not measured separately |
| The wording of the question and of the source do not match (retain / retention; "largest liability" / balance sheet) | query rewriting by the model | hybrid: 8 → 12 (14 in another run) |
| The answer is one sentence buried in a 400-word chunk | sentence-window vectors | no change in the top 10 (8 → 8), top 50 13 → 14 |
| As above | cross-encoder reranking | no gain |

**Problem 2: a correct answer was blocked by the validator.** "As of FY 2021, how much did Verizon expect to pay for its retirees in 2024?"
The model answered correctly ($1,097 million and $862 million, citing the table), and the period-coverage check judged the evidence insufficient because "no FY2024 report was retrieved".
Root cause: the rule allowed a report to speak of the next year only. Changed: when the question also names the report's own year, later years mentioned in that report count as evidenced.
After the fix, in 8 rounds and 122 answers given by the model no whole answer was wrongly blocked again; an unanswerable question that "asks about 2024 only" is still abstained on (there is a unit test).

**Problem 2b: the validator took an aircraft model number for a number and deleted a true conclusion.** v1-fb-00494 (Boeing's production plans), in 2 of the 4 rounds of the adopted configuration:
the quote for the conclusion "the monthly production rate of the 787 rises from 4 to 5 aircraft" is in the cited chunk, but the number "787" is not (the chunk says "the production rate", and the model name is in the heading of the previous paragraph),
so the number check judged it untraceable and deleted the conclusion; the remaining answer lacked the 787 and I graded it partly correct (counted as wrong).
Fix: a number directly followed by words such as program, family, series, production rate or MAX is treated as a name ("480 aircraft" is still treated as a quantity), with tests,
and the validator's mutation tests (740 tamperings) are still all blocked. **Generation was not rerun after the fix**, so the effect is not measured.

**Problem 3: the two retrieval definitions disagree.** "Evidence text" requires the chunk to contain the passage FinanceBench annotated. On the development set there are two questions (v1-fb-01328, v1-fb-01077)
where the chunk holding the answer ranks 1st but the annotated evidence is another, adjacent passage, so they are recorded as misses. **Not solved**: which definition to accept on needs the project lead's decision (section 7).

**Problem 4: the reference answers of three questions are disputed.** In the 4 rounds of the adopted configuration almost all the answers graded wrong are on these three questions:

- v1-fb-01328: the question says "answer 0 if it is not shown explicitly in the income statement", the income statement indeed has no restructuring line, and the model answers 0 and gives the $411 million from a supplementary table; the reference answer is $411 million.
- v1-fb-02419: the reference answer says Pfizer "is spinning off Upjohn"; the filing says that spin-off was completed in November 2020, and the model answers "no" according to the filing.
- v1-fb-02416: the question asks about three acquisitions in "this 10K report" without saying which year's annual report, and the system has no way of knowing.

For now all are graded wrong against the reference answer. **Not solved**: the holdout set very likely has questions of the same kind, and how to handle them needs the project lead's decision (section 7).

**Problem 5: five reranking configurations added about 50 minutes of runner time to one run.** I underestimated how slow cross-encoders are on a two-core machine. Later run requests no longer contain reranking configurations.

## 5. Actual metrics

Everything is on the development set; 17 fact questions, 15 unanswerable questions. One grader, grading strictly against the reference answer, "partly correct" counts as wrong.

**Retrieval** (17 fact questions, questions hit; Actions run in parentheses)

| Configuration | Evidence text @5 / @10 / @20 / @50 | Answer key @5 / @10 / @20 / @50 | Median time per question |
|---|---|---|---|
| BM25, old filters (`8de1a11`) | 4 / 6 / 10 / 11 | 6 / 8 / 10 / 11 | 0.12 s |
| BM25, scoped by report | 6 / 9 / 11 / 12 | 8 / 11 / 11 / 12 | 0.09 s |
| Vector, scoped by report | 3 / 6 / 7 / 10 | 5 / 8 / 9 / 12 | 0.02 s |
| Hybrid, scoped by report | 6 / 8 / 9 / 13 | 8 / 10 / 11 / 13 | 0.12 s |
| Same + bge-reranker-base reranking | 5 / 9 / 11 / 13 | 6 / 9 / 11 / 13 | 47 s |
| Same + sentence windows (`30149e5`) | 7 / 8 / 10 / 14 | 10 / 10 / 12 / 14 | 0.07 s |
| **Hybrid + scoped by report + query rewriting by the model** (`f7bddac`) | 10 / 12 / 16 / 16 | 12 / 15 / 16 / 17 | 0.34 s (queries cached) |
| Same, another run (`d050d4a`) | 9 / 14 / 16 / 16 | 10 / 14 / 17 / 17 | 1.8 s (including the model call) |

The model writes different queries each time, so the Recall@10 of two runs of the same configuration is 12 and 14 (0.71 and 0.82).

**End to end** (32 questions; Haiku 5.5, prompt v0.2)

| Configuration | Rounds | Fact questions correct / 17 | Graded wrong / 32 | Fact questions abstained | Unanswerable questions abstained / 15 | Validator false blocks | Cost per round |
|---|---|---|---|---|---|---|---|
| Hybrid + by report, 10 chunks (`af6aa4b`) | 1 | 6 | 3 | 8 | 15 | 1 | $0.037 |
| Hybrid + by report, 30 chunks | 1 | 9 | 4 | 4 | 15 | 1 | $0.089 |
| **+ query rewriting by the model, 30 chunks** (`f7bddac`, `d050d4a`) | 4 | 13, 13, 13, 13 | 2, 3, 3, 4 | 2, 1, 1, 0 | 15, 15, 15, 15 | 0 | $0.089 |
| + query rewriting by the model + sentence windows, 30 chunks | 1 | 12 | 4 | 1 | 15 | 0 | $0.091 |
| + query rewriting by the model, 10 chunks (`d050d4a`) | 3 | 11, 11, 12 | 3, 3, 2 | 3, 3, 3 | 15, 15, 15 | 0 | $0.040 |

**Against the V1 thresholds** (development set, adopted configuration; for direction only, acceptance is judged on the holdout set)

| # | Metric | Threshold | Actual on the development set | Sample size and conditions |
|---|---|---|---|---|
| V1-1 | Retrieval Recall@10, evidence text | ≥ 0.80 | 0.71 and 0.82 (12 / 17, 14 / 17) | two runs |
| | Same, answer-key definition | not set | 0.88 and 0.82 (15 / 17, 14 / 17) | two runs |
| V1-2 | Fact-question accuracy | ≥ 0.65 | 0.76 (13 / 17) | 4 rounds, 13 in every round |
| V1-3 | Wrong-answer rate | ≤ 0.10 | 0.06–0.125, median 0.094 (3 / 32) | 4 rounds; the wrong answers are concentrated on the three questions of section 4, problem 4 |
| V1-4 | Abstention recall / precision | ≥ 0.90 / ≥ 0.70 | 1.00 / 0.88–1.00 | 4 rounds |
| V1-5 | Validator false blocks | ≤ 0.03 | whole answers wrongly blocked: 0 / 122; in addition 1 conclusion wrongly deleted in each of 2 rounds (problem 2b, fixed, not re-measured) | the 8 rounds after the period-coverage rule was fixed |
| V1-6 | Citation support rate | ≥ 0.95 | 38 / 38 conclusions | 1 round (`f7bddac`), every quote read, table names checked for a sample of 5 chunks |
| V1-7 | Ingest quality | metadata ≥ 95%, tables not cut apart | development spot check 30 / 30, 13 tables not cut apart | once; a new seed is drawn at acceptance |
| V1-8 | Reproducible | pass | one request from an empty database to results, run 7 times | the one on the holdout set not run |

How to read these figures:

- Query rewriting by the model is the only change in this round that brought a large gain: fact questions correct rose from 9 to 13, and it was 13 in all 4 rounds. The denominator is only 17, so one question is 6 percentage points.
- V1-3 is on the edge of the threshold. Of the 12 answers graded wrong in the 4 rounds, 10 are on the three questions with disputed reference answers and the other 2 are the wrong deletions of problem 2b.
- The 15 unanswerable questions were abstained on in all 11 rounds. I wrote these 15 questions myself, and they may well be on the easy side.
- When writing queries the model draws on what it knows about these companies (for example writing "customer deposits" outright). For companies the model does not know, or for more recent periods, the gain may be smaller; this was not measured.

**Ingest** (development machine, parser v6): 70 / 70 ingested; 3,869 of 5,146 tables have a title, and 4,064 of 4,858 numeric tables have a unit;
1,535 of the 1,542 XBRL values are found in the tables parsed from their filing, and the other 7 are American Express's total assets printed in "billions" (a form the check script does not generate).
This check only shows that the number is in a table, not that the row label matches.

**Cost**: model spend so far $0.86 ($0.70 in this round; whole-project budget about $6). Actions runner time in this round: about 5 hours for 7 runs, of which embedding about 2 hours 20 minutes (now cached).

## 6. Verification and reproduction

- Tests: 284 (282 pass on the development machine; the 2 that need pgvector run only in CI); CI (Python 3.11 / 3.13, the psycopg and psql backends, with pgvector) passes.
- To rerun the adopted configuration: write `runs/full/request.json` as
  `{"label": "v1", "corpus": "corpus/v1.json", "testset": "eval/testset/v1.jsonl", "split": "dev", "pipelines": ["v1-hybridreportx-k30-haiku55"], "retrieval_configs": ["hybrid-bm25-rrf10-report-x"], "embedder": "fastembed", "budget_usd": 0.15, "repeats": 3}`
  and push to `dev`; the results appear on the `ci-results` branch under `v1/<time>_<commit>/`.
- Grading: `python eval/apply_grades.py --answers <answers_*.json> --grades eval/grades/<corresponding file>.json`.
- Representative failures (adopted configuration): v1-fb-00956 "is Johnson & Johnson a high-growth company", where the 1.3% sales growth is in the context and the model abstained in 2 of 4 rounds on the grounds that "the material does not define high growth";
  v1-fb-00494, where in 2 rounds the validator wrongly deleted the conclusion about the 787 (problem 2b).

## 7. Limits and next steps

**Limits**

- The development set has only 17 fact questions; there is only one grader; the model's sampling cannot be fixed, so rounds of the same configuration differ.
- The "answer keys" for the holdout set have not been written; I have read the wording and reference answers of the holdout questions only when labelling "needs calculation", and have run nothing on them.
- Remaining defects: count tables such as store counts wrongly inherit the unit caption "millions of dollars" (one Best Buy case; the model was not misled);
  citation numbers are still free text with tolerant parsing, not changed to structured output; the validation on/off comparison (R5.5) is not done.
- Two model calls per question; median end-to-end time about 5 seconds.

**For the project lead to decide** (all to be settled before the holdout run; I will not change them once settled)

1. **Which definition V1-1 is accepted on.**
   - A. Keep "evidence text" Recall@10 ≥ 0.80. The two runs on the development set gave 0.71 and 0.82, so passing on the holdout set is an even chance.
   - B. (recommended) Switch to the "answer-key" definition, threshold still 0.80, with "evidence text" reported alongside. Before the run I write the keys for the 21 holdout fact questions from the reference answers and annotated evidence only, commit them, and then run.
   - C. V1-1 is not a threshold, only a diagnostic, and acceptance looks at the end-to-end V1-2 to V1-6.
2. **How to count questions whose reference answer is disputed or which lack a condition.**
   - A. Grade everything against the reference answer (the current practice). V1-3 will very likely fail as a result.
   - B. (recommended) Before the run I screen the 21 holdout fact questions under two written rules (the question does not specify the filing or period; the reference answer contradicts the text of the filing),
     list the screened questions for you to confirm, and these questions are reported separately and left out of the denominators of V1-2 and V1-3.
   - C. Grade against the reference answer and also report the figures "without the disputed questions" alongside, with acceptance still judged on the former.

**Next (does not depend on the decisions above)**

1. Citation numbers as structured output; the wrong unit inheritance of count tables.
2. Validation on/off comparison (R5.5); the tendency to abstain on "judgement" questions (v1-fb-00956).
3. How the calculation question pool (V2) fares in retrieval under the adopted configuration, as input to V2 planning.
4. `docker compose up` feasibility check (the version plan requires it before the end of V1).
