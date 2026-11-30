# V1 acceptance report: factual question answering (70 EDGAR filings)

Date: 2026-11-24 (UTC). Code used for the acceptance run `fbb31b3`; results on the `ci-results` branch, `v1-holdout/20261124T154717Z_fbb31b3/`.

**Conclusion: 7 of 8 thresholds are met; V1-3 (wrong-answer rate) is not: the 3 rounds are 4 / 36, 4 / 36 and 3 / 36, median 0.111, against a threshold of ≤ 0.10 — 1 question too many.**
Under the rules the threshold is not lowered, and whether V1 is closed with this gap is for the project lead to decide (section 7).

The development process (the work on retrieval, the choices among the approaches) is in `reports/v1b-retrieval-and-first-generation.md`; only acceptance is covered here.

## 1. Goal and scope

V1 promised: within the agreed corpus and question types, factual question answering that can be evaluated repeatably, with citation validation and abstention when evidence is insufficient.

- Corpus: 3 10-Ks and 4 10-Qs for each of 10 companies, 70 original EDGAR HTML filings in all (`corpus/v1.json`).
- Question types: fact questions (the FinanceBench questions that fall inside the corpus and need no calculation) and unanswerable questions (self-written). The 17 questions that need calculation are left to V2.
- Acceptance set: the holdout set of 36 questions (21 fact, 15 unanswerable), on which nothing had been run before this.

## 2. Completion status and deliverables

| Item | Status |
|---|---|
| 70 filings parsed and ingested, tables with titles and units, XBRL values ingested | Verified |
| Retrieval: BM25 + vector hybrid, scoping by report, query rewriting by the model | Verified (holdout set) |
| Fixed-pipeline generation + output validation (citations exist, numbers traceable, period coverage) | Verified (holdout set) |
| Test set of 68 questions, half development and half holdout, screening rules, answer keys | Done |
| One request from an empty database to results, results carry commit id, configuration, data and model versions | Verified |
| V1-3 wrong-answer rate | **Not met** |
| Structured output for citation numbers, validation on/off comparison (R5.5), `docker compose up` feasibility | Not done |

The project lead's two decisions before the holdout run (2026-11-24): the V1-1 threshold stays and is judged by the "answer-key" definition, with "evidence text" reported alongside;
disputed questions and questions lacking a condition are screened out under written rules and reported separately. Screening result: 3 development questions, 0 holdout questions.

## 3. Implementation and key choices

The configuration adopted (fixed before the holdout run, not changed after it):

- Retrieval `hybrid-bm25-rrf10-report-x`: BM25 + bge-small-en-v1.5 vectors, RRF constant 10; first determine which filings the question is about, then search;
  before retrieval Haiku 5.5 writes 3 more queries for the question, and all the rankings are fused together.
- Generation `v1-hybridreportx-k30-haiku55`: Claude Haiku 5.5, prompt v0.2, 30-chunk context, output validation on.
- Two model calls per question, median end-to-end time about 5.2 seconds, cost about $0.0027 per question.

## 4. Problems and how they were solved

**Problems exposed at acceptance (none fixed; the holdout set cannot be used for tuning)**

1. **Reading the question differently from the reference answer** (the bulk of what was graded wrong in each round).
   - v1-fb-01009, v1-fb-01028: "in which regions does it mainly operate". The system answered with countries, quoting the filing's own words ("our largest operations in the United States, Mexico, Russia…"),
     while the reference answer lists the large regions by segment. Graded wrong in all 3 rounds.
   - v1-fb-01902: "the best-performing category by revenue". The system answered with the category with the largest revenue, while the reference answer means the fastest-growing category. Graded wrong in all 3 rounds (the grading definition for this question was written before the run).
   - The answers to these three questions are all supported by quoted source text and are not fabrications; but graded strictly against the reference answer they are wrong.
2. **Incomplete answers**: v1-fb-01226 (the reasons for the change in 3M's operating margin) in 2 of 3 rounds did not mention the special items the reference answer names (litigation, the exit from PFAS, the exit from Russia), although the relevant paragraphs were in the context.
3. **Did not answer when it should have**:
   - v1-fb-01351 (by how much did American Express's effective tax rate change) was abstained on in 2 of 3 rounds, with the reason "this needs a subtraction and I am not allowed to calculate", although it had cited both tax rates.
     The root cause is the prompt's rule "do not calculate yourself"; it is handled together with wiring in the compute tool in V2.
   - v1-fb-00720, v1-fb-00723 ("is gross margin / operating margin applicable to this kind of company") were abstained on in all 3 rounds. The reference answer is a judgement not stated in the filing, and the system will only say what has a source.
4. **Retrieval**: by the "evidence-text" definition Recall@10 is 15, 15, 16 / 21, below 0.80; by the "answer-key" definition set by the project lead it is 16, 17, 17 / 21, just over the threshold.
   Those that never made the top 10 are v1-fb-00702, v1-fb-01028 and v1-fb-01290.

**The last problem fixed before acceptance**: the validator took an aircraft model number such as "787" for a number (it twice wrongly deleted a true conclusion on the development set). In the 3 holdout rounds the validator raised no issue at all.

## 5. Actual metrics

Holdout set, 36 questions (21 fact, 15 unanswerable); 3 generation rounds, 3 retrieval evaluations; one grader (Claude), grading strictly against the reference answer, right only when all the key points are there.

| # | Metric | Threshold | Each round | Median | Result |
|---|---|---|---|---|---|
| V1-1 | Retrieval Recall@10, answer-key definition | ≥ 0.80 | 16 / 21, 17 / 21, 17 / 21 | 0.810 | met |
| | Same, evidence-text definition (reported alongside) | — | 15 / 21, 15 / 21, 16 / 21 | 0.714 | — |
| V1-2 | Fact-question accuracy | ≥ 0.65 | 14 / 21, 15 / 21, 15 / 21 | 0.714 | met |
| V1-3 | Wrong-answer rate | ≤ 0.10 | 4 / 36, 4 / 36, 3 / 36 | 0.111 | **not met** |
| V1-4 | Abstention recall / precision | ≥ 0.90 / ≥ 0.70 | 15 / 15 in all three rounds; 15 / 18, 15 / 17, 15 / 18 | 1.00 / 0.833 | met |
| V1-5 | Validator false blocks | ≤ 0.03 | 0 / 55 answers given by the model; no conclusion deleted | 0 | met |
| V1-6 | Citation support rate | ≥ 0.95 | round 1: 55 / 55 conclusions | 1.00 | met |
| V1-7 | Ingest quality | metadata ≥ 95%, tables not cut apart | 30-chunk spot check (seed 0.77): 30 / 30; 10 tables complete | — | met |
| V1-8 | Reproducible | pass | one request runs from an empty database to results | — | met |

Fact questions round by round:

| Round | Right | Graded wrong | Abstained |
|---|---|---|---|
| 1 | 14 | 4 (01009, 01028, 01226, 01902) | 3 (00720, 00723, 01351) |
| 2 | 15 | 4 (01009, 01028, 01226, 01902) | 2 (00720, 00723) |
| 3 | 15 | 3 (01009, 01028, 01902) | 3 (00720, 00723, 01351) |

How to read this:

- Against the V0 baseline (fact questions 3–4 / 8), accuracy rose from forty to fifty percent to 0.71; against the development set (13–14 / 17, about 0.76–0.82) it is slightly lower, a normal fall-back.
- V1-1 and V1-3 both sit right at the threshold: V1-1 passes with 1 more question and fails with 1 fewer; V1-3 is 1 question short. The denominators are only 21 and 36, so confidence in the conclusion is limited.
- Not one of the answers graded wrong fabricates a number or a quote: the quotes of all 55 conclusions in round 1 support the conclusions. The errors are "answering something other than what the reference answer means" or "answering incompletely".
- All 15 unanswerable questions were abstained on in all 3 rounds. I wrote these questions myself, and they may be on the easy side.
- V1-6 was checked for round 1 only; what I read is whether conclusion and quote match, and whether the quote is in the cited chunk is checked mechanically by the validator.
- The section labels of V1-7 are judged by "position in the file": PepsiCo prints its financial statements in Item 7, so its notes are labelled Item 7.

Cost: the acceptance run $0.31 (generation $0.293, query rewriting in the retrieval evaluation $0.012); about $1.35 for the project so far (budget about $6).

## 6. Verification and reproduction

- Request file (`runs/full/request.json`, commit `fbb31b3`):
  `{"label": "v1-holdout", "corpus": "corpus/v1.json", "testset": "eval/testset/v1.jsonl", "split": "holdout", "pipelines": ["v1-hybridreportx-k30-haiku55"], "retrieval_configs": ["hybrid-bm25-rrf10-report-x"], "embedder": "fastembed", "budget_usd": 0.20, "repeats": 3, "retrieval_repeats": 3}`
- Grade files: `eval/grades/v1-holdout_20261124T154717Z_v1-hybridreportx-k30-haiku55_r{1,2,3}.json`;
  `python eval/apply_grades.py --answers <answers_*.json> --grades <corresponding file>` recomputes the table above.
- The method for each threshold was written into `docs/version-plan.md` before the run ("How the holdout run is made") and was not changed after it.
- Tests: 286 (284 pass on the development machine; the 2 that need pgvector run in CI); CI passes on `fbb31b3`.
- The model's sampling cannot be fixed, so a rerun will not be word for word the same; the differences between the 3 rounds are in the table above.

## 7. Limits and next steps

**Limits**

- A small sample (21 fact questions), one grader, no second person's re-check.
- The holdout set has been used. After any later change aimed at V1, these 36 questions can no longer serve as the acceptance set.
- The system answers only what has a source: questions that need judgement or common knowledge ("is this metric applicable to this kind of company") are abstained on.
- When rewriting queries the model draws on what it already knows about these companies; for companies it is unfamiliar with, or more recent periods, the effect may be weaker; not measured.
- Remaining: citation numbers are still free text with tolerant parsing; count tables wrongly inherit unit captions; the validation on/off comparison (R5.5) is not done; `docker compose up` feasibility is not verified.

**For the project lead to decide: how to close V1**

- A. (recommended) Record "V1-3 not met", close V1 here and move on to V2. Reasons: it is short by only 1 question; the answers graded wrong are all supported by source text and err in angle of reading and completeness;
  the two kinds of problem exposed (unwilling to subtract, abstaining on judgement questions) are exactly within V2's scope; V2 will have a brand-new holdout set of its own, on which the wrong-answer rate is checked again against the same threshold.
- B. Fix first (prompt: when a question can be read two ways, answer both; allow two figures already cited to be compared directly), then write a new set of holdout questions (about 20 fact questions) and accept V1 again, and only then move on to V2.
  The price is about a day's work and about $0.5 of model cost.

**Next (needed under either choice)**: validation on/off comparison; structured output for citation numbers; `docker compose up` feasibility; the draft of V2's scope, test set and thresholds.
