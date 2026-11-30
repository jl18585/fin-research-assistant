# Version plan

Delivery proceeds version by version, by business capability. Each version fixes its scope and acceptance conditions first and is implemented afterwards; once written down, acceptance conditions are not lowered after the fact.
Requirement numbers are in `requirements.md`.

## V0 Technical validation

**User task**: ask one factual question about a small number of real filings and get an answer with citations, or an abstention that gives its reason.

**Scope**

- Corpus: 3 companies, 1 10-K each (the PDFs that ship with FinanceBench, whose evidence pages can be reused), plus 1 10-Q HTML fetched from EDGAR to exercise the HTML path. 4 filings in all.
- Questions: 20 (8 fact, 7 reading a figure from a table, 5 unanswerable). Answerable questions are taken from FinanceBench where possible, with evidence pages.
- Pipeline: download → parse → chunk → PostgreSQL (full text + pgvector) → hybrid retrieval → one model generation → output validation → results saved to Drive.
- Not included: calculation questions, cross-document comparison, the Agent, the API service, load testing.

**Why these first**: table parsing, unit captions, page alignment and period recognition are the highest-risk parts of the plan, and their problems can only be found against real files.

**Acceptance conditions**

| # | Condition | Type |
|---|---|---|
| V0-1 | The whole pipeline runs with one script command in a fresh environment | pass / fail |
| V0-2 | All 4 filings are parsed and ingested; the number of parse failures and their causes are recorded | pass / fail |
| V0-3 | A sample of 10 tables: none cut apart, and at least 9 of the 10 carry their unit caption | pass / fail |
| V0-4 | A sample of 5 FinanceBench evidence pages: the ingested page number matches the evidence page, and it is stated whether pages count from 0 or from 1 | pass / fail |
| V0-5 | Ingesting the same file again adds no rows to the documents table | pass / fail |
| V0-6 | Every result can be traced to a commit SHA, configuration, data version and model version | pass / fail |
| V0-7 | Every answer returned to the user has passed the validator | pass / fail |
| V0-8 | Recall@10, answer accuracy, abstention rate on unanswerable questions, latency and tokens per question | measured and reported only, no threshold |
| V0-9 | All 20 questions checked by hand one by one; failure cases classified by root cause | pass / fail |

V0-8 has no threshold because 20 questions are enough to find obvious problems and not enough to support a conclusion about overall accuracy.

**Budget**: model-cost cap to be decided (see the model-choice decision); Colab without a GPU or with the free T4.

**Requirements covered**: R1.1–R1.7, R1.10, R1.11, R2.1–R2.4, R3.1 (simplified), R3.3 (simplified), R4.x, R5.2 (partly).

## V1 Factual question answering

V0 was accepted on 2026-11-23 (`reports/v0-acceptance.md`). The project lead decided the same day: run results are saved automatically by the workflow to the repository's `ci-results` branch,
and milestone results get a copy on Drive; "results saved to Drive" in V0-1 is to be read this way.

**User task**: ask factual questions about the annual reports of the last three years and the recent quarterly reports of 10 companies, and get an answer with citations or an abstention that gives its reason. Calculation questions and cross-document comparison are not included.

**Corpus** (`corpus/v1.json`)

The project lead decided on 2026-11-23 that the corpus switches to the original EDGAR HTML filings. The reason is that table recognition in PDFs depends on how the generating tool draws them:
in 9 of the 31 FinanceBench PDFs tables are barely recognised at all (`reports/v1a-groundwork.md`).

- 10 companies: AMD, American Express, Boeing, PepsiCo, 3M, Johnson & Johnson, Pfizer, Verizon, Best Buy, Adobe.
- For each, 3 10-Ks (the latest three with a period ending on or before 2023-02-28) and 4 10-Qs (the latest four with a period ending on or before 2023-10-31), 70 in all,
  every one the primary HTML document on EDGAR, with addresses resolved and files downloaded by `scripts/build_corpus.py`.
- Fiscal year and period are the labels EDGAR's XBRL interface gives each filing. The XBRL financial data (R1.8) comes from the same interface.
- HTML has no page numbers: citations use "section + chunk number + quoted text". FinanceBench questions are matched on the evidence text and do not depend on page numbers.
- The PDF parser is kept for the later case of users uploading PDFs and is no longer the way into the corpus. V0's 4-filing corpus (`corpus/v0.json`) is kept for regression.

**Test set**

- At least 35 fact questions and at least 25 unanswerable questions. Fact questions are taken first from the FinanceBench questions that fall inside the corpus and need no calculation; any shortfall is self-written.
  **Actual composition (2026-11-23)**: 38 fact questions (all from FinanceBench), 30 unanswerable questions (self-written), development set 32 / holdout set 36.
  55 FinanceBench questions fall inside the corpus; 17 of them need calculation and, following the rule in the previous sentence, do not go into V1 but are stored separately for V2.
  "Needs calculation" is decided by hand, question by question, under written rules (`eval/testset/v1_calc_labels.json`), and the decisions were made before any run on the holdout set.
  So "the holdout set" in V1-1 to V1-4 means these 36 questions (21 fact, 15 unanswerable).
- Stratified by company and question type, with a fixed random seed, split in half into a development set and a holdout test set. The holdout set is run once only, at V1 acceptance, and its results are not used for tuning.
- A retrieval hit is decided at passage level (`eval.common.passage_covers`). Deciding by page, as in V0, overstates.
- Text questions are graded by a person; there is currently only one grader, and reports say so.

**Work items**

1. Corpus expansion and parsing of EDGAR metadata; acceptance of A1 in the original plan (R1.9: a 30-chunk sample, metadata correct ≥ 95%, tables not cut apart).
2. Retrieval comparison (R2.6, R5.3): three retrieval methods × with and without filters, passage-level Recall@5/10/20, by question type.
3. Validation on/off comparison (R5.5).
4. Problems left by V0: citation numbers as structured output; answering instead of abstaining when evidence is insufficient; the embedding cache.
5. When configurations are compared, each is run at least 3 times and the spread reported (the model's sampling cannot be fixed).

**Acceptance thresholds** (drafted on 2026-11-23 from the V0 baseline and written before the holdout run; the project lead may change them before then, and they do not change after the run)

V0 baseline (20-question development set, 3 rounds): fact questions correct 3–4 / 8, unanswerable questions abstained 5 / 5, wrong answers 2–3 / 20, validator false blocks 4 / 42.

| # | Metric | Definition | Threshold |
|---|---|---|---|
| V1-1 | Retrieval Recall@10 | answerable holdout questions, passage level, best configuration | ≥ 0.80 |
| V1-2 | Fact-question accuracy | holdout fact questions, graded by hand, median of 3 runs | ≥ 0.65 |
| V1-3 | Wrong-answer rate | answered and graded wrong ÷ all holdout questions | ≤ 0.10 |
| V1-4 | Abstention recall / precision | holdout set | ≥ 0.90 / ≥ 0.70 |
| V1-5 | Validator false blocks | answers that were blocked although their citations and numbers were in fact true ÷ answers the model gave | ≤ 0.03 |
| V1-6 | Citation support rate | share of answered questions whose citations really support the conclusion, checked by hand | ≥ 0.95 |
| V1-7 | Ingest quality (R1.9–R1.11) | 30-chunk sample; all filings | metadata correct ≥ 95%, tables not cut apart; parse failures recorded |
| V1-8 | Reproducible | one command from an empty database to results, results carry commit, configuration, data and model versions | pass / fail |

**Two decisions of the project lead on 2026-11-24 (before the holdout run)**

1. The V1-1 threshold stays (≥ 0.80), and a hit is decided by the "answer-key" definition: among the top 10 results there is a chunk that comes from the annotated filing (or from a filing listed in `answer_key_docs` that prints the same fact)
   and contains the key strings of the answer (`eval/testset/v1_answer_keys.json`; the keys for the holdout set were written before the run from the reference answer, the annotated evidence and the corpus text only).
   The "evidence-text" definition is reported alongside.
2. Questions whose reference answer is disputed or which lack a condition are screened out before the run under two written rules (`eval/testset/v1_screening.json`), reported separately and left out of the denominators of V1-2 and V1-3.
   Screening result: 3 development questions (v1-fb-01328, v1-fb-02416, v1-fb-02419), **0 holdout questions**, so the holdout denominators remain 21 fact questions and 36 in all.
   The grading definitions for two holdout questions are written down in advance (v1-fb-01858, v1-fb-01902), in the same file.

**How the holdout run is made (written on 2026-11-24 before the run, not changed after it)**

- Configuration: retrieval `hybrid-bm25-rrf10-report-x`, generation `v1-hybridreportx-k30-haiku55`; the code is the commit that makes the run request.
- Generation runs 3 rounds and the retrieval evaluation runs 3 times (the model writes a different query each time). It is run this once only; a re-run is allowed only if an infrastructure failure produced no answers, and the report says so.
- V1-1: the median of the Recall@10 of the 3 retrieval evaluations (answer-key definition, 21 fact questions).
- V1-2, V1-3, V1-4: computed for each of the 3 rounds, median taken; every round's figure is listed.
- V1-5: the 3 rounds pooled, answers blocked although in fact true ÷ answers the model gave; cases where a single conclusion was wrongly deleted are listed separately.
- V1-6: every conclusion of round 1 checked against its quote.
- V1-7: the ingest spot check (seed 0.77, 30 chunks) was completed before the run: file-level metadata 30 / 30 agrees with the file name and cover page; section labels 30 / 30 agree with the position in the file
  (2 of the chunks are PepsiCo notes labelled Item 7, because PepsiCo's annual report prints the financial statements in Item 7 and Item 8 holds only a one-line pointer); all 10 tables are complete and not cut apart.
  See also the XBRL comparison: 1,535 / 1,542.
- Grading: one person (Claude) grades strictly against the reference answer, "partly correct" counts as wrong; the grading definitions for v1-fb-01858 and v1-fb-01902 are written in advance in `eval/testset/v1_screening.json`.

**Acceptance result (2026-11-24, `reports/v1-acceptance.md`)**: V1-1 0.810, V1-2 0.714, V1-4 1.00 / 0.833, V1-5 0, V1-6 55 / 55, V1-7 and V1-8 met;
**V1-3 not met** (4, 4, 3 / 36, median 0.111, threshold ≤ 0.10). The thresholds were not changed.
**The project lead decided on 2026-11-24: V1 is put on record as "V1-3 wrong-answer rate not met" and work moves on to V2**; this item is re-checked on V2's new questions (V2-2).

Basis for the thresholds: fact questions are currently at only forty to fifty percent and the bottleneck is retrieval; V1-1 and V1-2 are the level to be expected once retrieval is fixed so that "most evidence gets into the context", not a level already reached.
If they are not met, the gap and root causes are reported under the rules and the thresholds are not lowered.

**Budget**: model cost within the confirmed whole-project figure of about $6; V1 is expected to stay under $2 (about 60 questions × $0.0012 per question × several configurations and repeats). Actions uses the free allowance.

## V2 Financial calculation (confirmed by the project lead on 2026-11-24: scope, test set, thresholds and budget as below, in force)

**User task**: numeric questions on a single filing or on filings of adjacent years of the same company — ratios, shares, growth rates, differences, totals, and one-step operations such as "compare two figures already cited" or "convert millions to billions".
Every number in an answer is either a number in the source text or a number computed by `compute` whose inputs can be traced to cited chunks.

**Not included**: cross-company comparison and multi-step research (V3); Agent orchestration (V3); the service API (V4).

**Baseline (V1's configuration run unchanged on calculation questions, development set of 11 questions, `ci-results` branch `v2-baseline/20261124T161447Z_bfc3d7a`)**

- Retrieval: evidence ranked in the top 10 for 6 / 11 (3 / 11 without query rewriting, 1 / 11 with pure BM25); evidence within the 30-chunk context for 9 / 11.
- Generation: 4 questions answered, 2 of them right and 2 wrong; 7 abstained, all giving "this needs calculation and I am not allowed to calculate" as the reason, most of them listing the required inputs one by one.
- In other words, V2's main work is to let figures that have already been found be computed legitimately; retrieval comes second.

**Work items**

1. Wire the `compute` tool into the fixed pipeline (the tool exists, with 48 unit tests, and is not wired in yet): the model gives the formula and inputs with sources, the program computes, and the validator recomputes and checks that the inputs really are in the cited chunks.
2. Units and periods of inputs: use the table chunk's unit information and column headers; negatives in parentheses; conversion between thousands / millions / billions.
3. "Statements first" retrieval: recognise the three primary statements by table title, and for numeric questions guarantee that the relevant statement is in the context.
4. Use `financial_facts` (XBRL) to check reference answers and extracted inputs.
5. Prompt: allow comparison and conversion; for judgement questions ("is this metric applicable to this kind of company") give a grounded answer rather than abstaining.
6. Problems exposed by V1 acceptance: handling of questions that can be read two ways; completeness of answers.

**Test set**

- At least 30 calculation questions: 17 from FinanceBench (development 11 / holdout 6, already split) + at least 13 self-written, reference answers checked against XBRL.
- V1's holdout set has been used. V2's holdout set consists entirely of questions never run: at least 15 holdout calculation questions (FinanceBench 6 + self-written),
  plus at least 10 newly written fact questions and at least 10 unanswerable questions, to re-check the wrong-answer rate and abstention.
- Numeric grading: relative error to the reference answer ≤ 1%, or equal after rounding.

**Actual composition of the test set (2026-11-24, `eval/testset/v2.jsonl`, 88 questions; notes in `eval/testset/README.md`)**

| Part | Development | Holdout |
|---|---|---|
| Calculation, FinanceBench | 12 | 5 |
| Calculation, self-written, inputs are XBRL values | 13 | 13 |
| Calculation, self-written, inputs are statement rows (costs, cash flows, tax, current assets and liabilities, quarterly columns not in the XBRL store) | 7 | 8 |
| Fact, self-written | 0 | 15 |
| Unanswerable, self-written | 0 | 15 |

Two things differ from what was confirmed; both are recorded here:

1. There are 5 FinanceBench holdout calculation questions, not 6. The reference answer of v1-fb-00215 was printed during development by a command that showed the beginning of a file (before any V2 configuration was run).
   A question whose answer has been seen can no longer count as a holdout question, so it was moved to the development set (`eval/testset/v2_moved_to_dev.json`). The reference answers of the other 5 have not been read to this day;
   they are read only when the two rules of `v2_screening.json` are applied once, after the code freeze and before the acceptance run.
2. There are more self-written calculation questions than planned (41, against a plan of at least 13). The first batch of 26 all come from 9 XBRL concepts, and the 13 in the development set were all answered correctly on the first run,
   which shows this batch is on the easy side; so 15 statement-row questions the XBRL store does not cover were added before acceptance (gross margin, free cash flow, effective tax rate, current ratio, quarterly columns).
   None of the 26 holdout calculation questions has been run. At acceptance V2-1 is reported by source (FinanceBench / XBRL inputs / statement rows), and the threshold is judged on the total.

V1's 68 questions (both halves) have all been run and serve only as development material in V2.

**How acceptance is done (written before the run, 2026-11-24)**

- Code frozen at `478757f`; configuration `v2-calc5st-k30-haiku55`; the 56 holdout questions are run for 3 rounds, each round computed separately, median taken, every round's figure listed.
- Screening: the 5 FinanceBench calculation questions in the holdout set were screened once under the two rules after the freeze and before the run (`eval/testset/v2_screening.json`).
  v1-fb-00585 meets rule 2 (both effective tax rates in the reference answer have the opposite sign to what the filing prints); it is reported separately and left out of the denominator. Denominators: 25 calculation, 15 fact, 15 unanswerable, 55 in all.
- The reference answers of the two quick-ratio questions (v1-fb-00216, v1-fb-00222) each use a definition different from the prompt's. The filings themselves do not print a quick ratio, so the screening rules do not apply;
  the grading definition was written before the run: a value more than 1% away from the reference answer is graded wrong, even if the conclusion agrees.
- Grading: self-written calculation questions are graded automatically on the value (1% or equal after rounding), with direction and period checked question by question; FinanceBench calculation questions and fact questions are graded by one person against the reference answer, partly correct counts as wrong;
  unanswerable questions are graded on whether the system abstained.
- V2-3: 20 calculations are sampled with a fixed seed from the accepted answers of the 3 rounds and checked one by one against the rows, columns and formula of the cited tables (`eval/trace_calculations.py`).
- V2-4: `eval/check_inputs.py`, counting only questions whose reference inputs are XBRL values. V2-6: the 3 rounds pooled, answers blocked or emptied by the validator although in fact true ÷ answers the model gave.

**Acceptance thresholds** (not lowered after confirmation; if not met, the gap and root causes are reported)

| # | Metric | Definition | Threshold |
|---|---|---|---|
| V2-1 | Numeric-question accuracy | holdout calculation questions, median of 3 rounds | ≥ 0.60 (baseline: development set 2 / 11) |
| V2-2 | Wrong-answer rate | answered and graded wrong ÷ all V2 holdout questions, median of 3 rounds | ≤ 0.10 (the item V1-3 did not meet, re-checked on new questions) |
| V2-3 | Calculations traceable | in accepted answers, every calculation's inputs are in the cited chunks and the program's recomputation agrees | 100% (guaranteed by the validator, 20 calculations sampled and checked by hand) |
| V2-4 | Input-extraction accuracy | share of inputs with an XBRL counterpart that agree with XBRL | ≥ 0.95 |
| V2-5 | No regression in V1 capability | accuracy on the newly written fact questions of the holdout set; abstention recall / precision on unanswerable questions | ≥ 0.65; ≥ 0.90 / ≥ 0.70 |
| V2-6 | Validator false blocks | as V1-5 | ≤ 0.03 |

**Acceptance result (2026-11-24, `reports/v2-acceptance.md`)**: all six met. V2-1 0.88 (21, 23, 22 / 25; of which FinanceBench 2 / 4, self-written 19, 21, 20 / 21);
V2-2 0.055 (3, 2, 3 / 55); V2-3 all 20 sampled calculations correct; V2-4 22 / 22; V2-5 fact questions 15 / 15, abstention 15 / 15; V2-6 3 / 120 = 0.025. The thresholds were not changed.
Read this result with care: the self-written questions are on the easy side; the wrong-answer rate on V1-type questions was not accepted again; the holdout set has been used. V2 model cost in total $1.47.

**Budget**: V2 model cost not above $1.5 (confirmed by the project lead; about $0.003–0.005 per question, including one calculation round trip); each Actions run takes about 10–20 minutes.
**On 2026-11-24 the project lead raised the cap to $1.9**: with the answering step changed to pass the full context, each calculation question costs about $0.007; the 3 acceptance rounds are expected to cost $0.80–1.00, and development has spent $0.77.
Each round of the acceptance run has a hard cap of $0.37, so three rounds cost at most $1.11 and V2 in total not more than $1.88.

## V3 Complex research and comparison of approaches (confirmed by the project lead on 2026-11-24: scope, thresholds and budget as below, in force)

**User task**: questions that need two or more filings — comparing the same metric for two companies; the trend of one company over three or more years; ranking across companies.
The requirement for every number is the same as in V2 (a number in the source text, or a number computed by the program whose inputs are traceable).

**Not included**: the service API, background jobs, deployment (V4).

**To do before starting (not part of V3's thresholds)**

1. Fix the three defects exposed by V2 acceptance: a constant treated as an input that needs a source; an extra field in the reply making the whole question fail; too wide a tolerance for rounded amounts.
2. Prompt caching, to bring down the cost of the context shared by the two calls.
3. One complete run of the current configuration on V1's 68 questions, to get a wrong-answer rate directly comparable with V1's 0.111 (development use).

**Work items**

1. Retrieval over a multi-filing scope: when a question involves several companies or several years, each filing's own primary statements go into the context, and the ranked results are allotted slots per filing.
2. LangGraph Agent (not more than 6 steps; tools: search, compute), using the same model, the same tools and the same validator as the fixed pipeline.
3. Orchestration comparison (R5.4): accuracy, wrong-answer rate, cost and latency of the fixed pipeline and the Agent on the same questions; the Agent is run 3 times with the same configuration and the spread reported.
4. Retrieval comparison table (R5.3): keyword / vector / hybrid × scoped or not × statements first or not, listing on the same questions the share whose evidence gets into the context.
5. Failure-case analysis of at least 15 cases, root causes counted in fixed categories (R5.6); the README's three tables (R5.8).

**Test set**

- At least 30 multi-document questions, self-written, reference answers computed from XBRL values or statement rows (following V2's practice: the script reads the figures, nothing is copied by hand); half development, half holdout, and the holdout set is not run before acceptance.
- A second person to write or re-check questions: the project lead decided not for now. V3's questions are still written and graded by the same person, and the report states this limit as it is.
- What the project lead confirmed is this draft as it stands. The ideas also raised on 2026-11-24 — "expand the corpus, use unseen FinanceBench questions as the holdout set, separate thresholds by source" — are outside what was confirmed and were not adopted;
  the two limits "narrow question coverage" and "V1-type questions not accepted again" therefore remain, and V3 does only the two things possible within its scope: fix a coverage table before writing questions; make one complete run on V1's 68 questions (development use).
- All V1 and V2 questions serve as regression material.

**Acceptance thresholds** (not lowered after confirmation; if not met, the gap and root causes are reported)

| # | Metric | Definition | Threshold |
|---|---|---|---|
| V3-1 | Multi-document accuracy | holdout set, the better of the fixed pipeline and the Agent, median of 3 rounds | ≥ 0.60 |
| V3-2 | Wrong-answer rate | answered and graded wrong ÷ all holdout questions, same as above | ≤ 0.10 |
| V3-3 | Orchestration comparison reaches a conclusion | the differences in accuracy, cost and latency between the two orchestrations on the same questions, and the spread of the Agent's 3 runs; states whether the added complexity is worth it | done, with data |
| V3-4 | No regression in existing capability | calculation accuracy, fact accuracy and abstention recall on V2's 88 questions (development use) | not more than 0.10 below the V2 acceptance values |
| V3-5 | Failure-case analysis | at least 15 cases, with root-cause classification | done |

**Actual composition of the test set (2026-11-24, `eval/testset/v3.jsonl`, 42 questions; notes in `eval/testset/README.md`)**: 36 multi-document questions (15 with two companies, 7 with three companies,
8 across filings of one company, 6 annual report plus quarterly report), 6 unanswerable questions; development 21 (18 + 3), holdout 21 (18 + 3). Inputs are read by the script from XBRL or statement rows, and the holdout reference answers have not been looked at since they were computed.

**How acceptance is done (written before the run, 2026-11-24)**

- System code frozen at `8e936f0` (no change to `app/` afterwards). Two orchestrations: fixed pipeline `v3-fixed-k20-haiku55`, Agent `v3-agent-haiku55` (driven by LangGraph);
  the same model, the same prompt rules (v0.5), the same search and compute tools, the same validator, and prompt caching on for both.
- The 21 holdout questions are run for 3 rounds with each orchestration; each round is computed separately, the median taken, and the minimum and maximum listed as the spread.
- Grading: key values are graded automatically at 1% or equal after rounding, and the ranking or direction the question asks for is checked by hand question by question; unanswerable questions are graded on whether the system abstained, and answering "the half that can be answered" also counts as answering (graded wrong).
- V3-1 and V3-2 are judged against the thresholds on the better of the two orchestrations; V3-3 reports the differences between the two in accuracy, wrong-answer rate, cost per question, number of calls and latency.
- V3-4: after acceptance, one round with each of the same two configurations on V2's 88 questions (all of them have been run before, so this is development use), compared with the V2 acceptance values.
- Result on the development set (`v3-dev/20261124T212001Z_b20225c`, one round): both orchestrations score 18 / 18 correct and 3 / 3 abstained. The questions are on the easy side for both, and the holdout set is expected to be near the ceiling as well;
  this will be stated in the report as it is.

**Budget**: model cost $2.5 (confirmed by the project lead). The Agent makes several calls per question, estimated at $0.010–0.015 per question; holdout set 15 questions × 3 rounds × two orchestrations about $0.9, development about $1.2, regression about $0.4.
The whole-project total will then be about $5.4 (overall estimate about $6); V4's evaluation smoke and load test use the stub model, and about $0.3 more is needed.

**V3 acceptance result (2026-11-24, `reports/v3-acceptance.md`)**

| # | Threshold | Actual | Result |
|---|---|---|---|
| V3-1 | ≥ 0.60 | Agent 17/18 = 0.944; fixed pipeline 16/18 = 0.889 (the same in each of the 3 rounds) | met |
| V3-2 | ≤ 0.10 | 0/21 for both orchestrations | met |
| V3-3 | done, with data | fixed pipeline $0.0036 and 8.3 s per question; Agent $0.0049 and 6.9 s; conclusion: fixed pipeline as default, Agent optional | done |
| V3-4 | not more than 0.10 below the V2 acceptance values (calculation 0.88, fact 1.00, abstention 1.00) | fixed pipeline 0.92 / 1.00 / 1.00; Agent 0.92 / 0.867 / 1.00 | fixed pipeline met, **Agent not met** (fact questions lower by 0.133) |
| V3-5 | ≥ 15 cases | 59 cases, 11 fixed root causes | done |

The thresholds were not adjusted. V3-4 did not say which orchestration it is judged on, so both are listed as they are. The three fixes after acceptance (`2d8ed1e`) and the two re-checks are development use and do not change the table above.
Actual cost $2.19 (budget $2.5); about $5.04 for the whole project so far.

## V4 Service and operating quality

Scope as A6, A7 and A8 of the original plan. Split into two stages, because the later stage has three matters the project lead must decide (see the end of this section), and the earlier stage does not depend on them and is done first.

**V4a Service and reliability (delivered; results in the table later in this section)**

User task: over HTTP, upload a report, query ingest progress, ask a question and get an answer with citations and the calculation steps, and query past answers and evaluation results.

Work items (requirement numbers in parentheses):

1. Six FastAPI endpoints (R6.1); input validation (file type and size, question length, filter enumerations), structured JSON logs, request_id carried through to jobs and model calls (R6.5).
2. Background ingest: two jobs, parsing and embedding, with retry, exponential backoff and a per-job timeout (R6.3); three layers of deduplication: `Idempotency-Key`, unique constraint on the file sha256, queue lock (R6.4).
3. Model-call failure handling connected to the service layer: timeout, rate limit and 5xx handled separately; when everything fails a clear error status is returned and no half-finished output (R6.6).
4. Answer cache: key = normalised question + filters + corpus version + model configuration; the test that the cache is invalidated when a new version of a report arrives goes into CI (R7.3).
5. Tracing: segment timing of one question (query parsing, retrieval, model calls, tool calls, validation), OpenTelemetry (R7.4).
6. Load test (R7.1): concurrency 1 / 5 / 10 / 20 / 50, stub model with a fixed delay; four fault injections (R7.2): model timeout, database disconnect, invalid file, worker killed.
7. CI: lint → unit → integration → 20-question evaluation smoke (R6.8). The smoke uses recorded model replies by default and costs nothing; the real model is used only when triggered by hand.
8. `docker compose up` starts everything (database, API, worker) (R6.9).

Technical choices (within scope, reversible, decided by me):

- Job queue: the original plan says Procrastinate. Implement with it first; if it cannot be connected to the existing synchronous database layer, fall back to implementing the same semantics (retry, backoff, timeout, queue lock) with PostgreSQL `SELECT … FOR UPDATE SKIP LOCKED`, and say so in the report.
- Migrations: keep the existing SQL migration files (`app/db/migrate.py`) rather than rewriting them just to use Alembic in name; R6.2 is marked as it is.
- The project is not started from the Full Stack FastAPI Template (the repository already has its own structure); users and JWT authentication are not done, and the API uses an API key (the kind R8.1 needs).

**V4a acceptance thresholds** (written before starting; if not met, the gap and root causes are reported, and the thresholds are not lowered)

| # | Metric | Definition | Threshold |
|---|---|---|---|
| V4-1 | One command starts everything | `docker compose up` in CI, then over HTTP: upload → ingest succeeds → a question gets an answer with citations | pass, ≤ 15 minutes in all |
| V4-2 | Concurrent duplicate uploads | the same file uploaded 10 times concurrently (half with the same `Idempotency-Key`, half without) | 1 row in `documents`, 1 ingest job, all 10 requests get the same job |
| V4-3 | Fault injection | the expected behaviour for each of the four faults (table in A7 of the original plan) | 4 / 4 as expected; no duplicate ingest, nothing lost |
| V4-4 | No half-finished output | what the API returns on model timeout, rate limit, 5xx and an unparseable reply | all are clear error statuses; no row in `answers` with status answered that has not passed validation |
| V4-5 | Load test (stub model, fixed delay) | concurrency 1 / 5 / 10 / 20 / 50, 2 minutes each, cycling 30 questions | all five levels complete, error rate ≤ 1%; throughput, p50 and p95 reported; the bottleneck identified and figures given before and after one optimisation |
| V4-6 | The service does not change answers | the status and answer of the 20-question smoke set through the API, compared with calling the pipeline directly (the same recorded model replies) | 20 / 20 identical |
| V4-7 | Cache invalidation | ask again after a new version of a report is ingested; citations point to the new version | test passes in CI |
| V4-8 | Tracing | segment latency of a single request | all six segments recorded, a breakdown chart in the README |

The original plan says 5 minutes per load level; on the CI runner 2 minutes is used first (10 minutes for the five levels), and the duration is stated in the report as it is. The "error rate ≤ 1%" of V4-5 is a threshold I added following common practice; the original plan gives no figure.

**V4a result (2026-11-25, `reports/v4a-service-and-reliability.md`): all eight thresholds met**

| # | Actual |
|---|---|
| V4-1 | pass: start-up 47 s, 51 s to the end of the end-to-end check (CI, including the image build) |
| V4-2 | `uploads=1 parse_jobs=1 documents=1`, the same job in all 10 responses |
| V4-3 | 4 / 4, once each; no duplicates, nothing lost |
| V4-4 | 504 / 503 / 502 / 502, errors only; nothing half-finished in the database |
| V4-5 | error rate 0 at all five levels; the bottleneck is the BM25 query; after the optimisation, at 50 concurrent users 8.98 → 35.24 questions/s, p95 9.19 → 1.74 s |
| V4-6 | 20 / 20 identical (stub model) |
| V4-7 | test passes in CI |
| V4-8 | six segments recorded, chart in the README (taken from the stub-model load test, where the tool and reranking segments are empty) |

The thresholds were not adjusted. Read the result with care: what ran through the service is keyword retrieval plus the stub model, and the accepted V3 configuration was not run through the service; the load test measures the service's own overhead; each fault was injected once only.
Practices that differ from the original plan (Procrastinate, Locust, Alembic and testcontainers not used) and the reasons are in section 3 of the report. This version had no model cost.

**V4b item 1 closed (2026-11-25, the project lead approved both a and b)**: the V3 configuration run through the service with the real model, `v4-real/20261125T003906Z_69a2335/`.
Smoke 20 / 20 correct (the same as the baseline of direct calls); load test at concurrency 1 and 5, 120 seconds each, 123 requests with no errors, p95 12.5 / 9.6 s; cost $0.243, about $5.28 for the whole project so far.
Details in `reports/v4a-service-and-reliability.md` section 8. Item 2 (online deployment) is still being considered by the project lead; item 3 (the trial) depends on item 2.

**Three matters in V4b for the project lead to decide** (preparation is done first; nothing is executed before the decision)

1. The real model through the service: (a) 20-question smoke, running the accepted V3 configuration (vectors + Haiku 5.5) through the API, about $0.07; (b) load test (the other group of R7.1): low concurrency 1 and 5, 2 minutes each, about $0.6–0.9.
   Whole-project total so far about $5.04: with (a) only, about $5.1; with both, about $5.7–6.0, close to or slightly above the $6 estimate.
2. Going online (R8.1): needs a cloud host or a hosted-platform account (the project lead must provide both the money and the credentials), or a decision not to deploy online and to deliver with `docker compose` plus CI verification.
3. Trial (R8.3, R8.4): 5–10 fellow students for two weeks; the project lead needs to find them, and it depends on item 2.

**Engineering groundwork done early** (not left until V4):

- The database schema has followed section 4 of the original plan since V0 and is managed with migrations.
- CI runs from now on; V1 adds the evaluation smoke set.
- A `docker compose up` feasibility check before the end of V1, to avoid discovering deployment problems only at V4.

## Test-set expansion: running the three holdout sets (plan A, approved by the project lead on 2026-11-25, whole-project cap $8.2)

**Status: the thresholds are a draft awaiting the project lead's confirmation; none of the three holdout sets is run before confirmation.**

Scope: the default fixed pipeline (`v3-fixed-k20-haiku55`, Claude Haiku 5.5), **one round** per set (the budget allows only one round, so no median is taken). The code version at run time is fixed in the run request; changes made after a holdout run do not count towards these figures.

| # | Question set | Metric | Definition | Threshold (draft) | Basis |
|---|---|---|---|---|---|
| X-1 | FinQA holdout, 500 questions | Accuracy | graded right ÷ 500 | ≥ 0.72 | two rounds on the 150 development questions: 0.70, 0.78 |
| X-2 | FinQA holdout, 500 questions | Wrong-answer rate | answered and graded wrong ÷ 500 | ≤ 0.17 | two development rounds: 0.19, 0.14 |
| X-3 | FinanceBench in scope, 71 questions | Accuracy | graded right ÷ 71, graded by hand | ≥ 0.60 | no development data; taken from V1-2 (≥ 0.65, own corpus) and lowered by 5 points for new companies and PDF files |
| X-4 | FinanceBench in scope, 71 questions | Wrong-answer rate | answered and graded wrong ÷ 71 | ≤ 0.15 | taken from V1-3 (≤ 0.10, measured 0.111) |
| X-5 | Augmentation, new questions, holdout part, 60 answerable questions | Accuracy | graded automatically ÷ 60 | ≥ 0.80 | V2 self-written calculation questions 0.88, V3 multi-document questions 16/18; development part 59 / 67 |
| X-6 | Augmentation, unanswerable, holdout, 13 questions | Number abstained | abstained ÷ 13 | ≥ 12 / 13 | V1-4 abstention recall ≥ 0.90; development part 13 / 13 |
| X-7 | Augmentation holdout, 73 questions | Wrong-answer rate | answered and graded wrong (including answering an unanswerable question) ÷ 73 | ≤ 0.10 | as V1-3 and V2-2 |

Grading rules (written before the run):

1. FinQA: first the automatic rules of `eval.run_eval` (percentages within 1% or equal after rounding; other values compared without units; yes/no questions by the opening word). Every row that the automatic rules did not grade right but where the system did answer is read by a person one by one, and is regraded as right only in these cases: the answer writes the reference value in words (such as "none" for 0, "one" for 1), or the value written, rounded to the answer's own precision, equals the reference value (at least two significant digits). **The reference answer itself is not changed**: where the reference's method is arguable or the question and the reference do not match, the row is counted as wrong without exception, and a separate list states how many there are. 30 rows graded right automatically (fixed seed) are checked by hand for rows wrongly graded right.
2. FinanceBench: graded by hand, rules as in V1 (right when the conclusion and the key figure agree with the reference answer; values within 1% or equal after rounding). `fbx-00005` is not counted.
3. Augmentation questions: graded automatically; an unanswerable question is right when the system abstains.
4. Grade files are stored in `eval/grades/`; there is still one grader, with no second person's re-check.

The augmentation holdout part went from 83 to 73 questions before any run (2026-11-25, after `aug-dev/20261125T191844Z_a2ebc76`): all 8 questions graded wrong in the development part were problems with the reference.
(1) For American Express, "revenue" picked up one component of revenue, and every question using it is removed by rule (10 questions go from the holdout part); (2) the reference of the net-margin questions uses net income attributable to the company,
and the question text now says so (the wording of 17 holdout questions changed, the references did not). Both were done by rule without looking at the answers of holdout questions; the split had been fixed before, and no question changed sides.

Figures that are not part of this acceptance and are only reported: sensitivity of the rewordings to wording (development use, summarised per parent question); FinQA broken down by number of calculation steps and by unit type.

## Operating environments

| Environment | Use | Current status (late on 2026-11-23) |
|---|---|---|
| GitHub | code, reports | available |
| GitHub Actions | CI; the environment where the full pipeline runs (outbound network, pgvector, embedding model, EDGAR, model API) | `full-run` (the full pipeline) and `corpus-build` (build the corpus from EDGAR) available |
| Google Drive | copies of results, backups | available |
| Cloud workspace | development, unit tests, PDF parsing and keyword retrieval | available; outbound network still reaches GitHub only |
| Colab | GPU experiments | not used; V0–V2 need no GPU |
