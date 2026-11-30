# V2a: development of financial calculation (before the acceptance run)

Date: 2026-11-24 (UTC). Code `c7aa785`. This document reports results on the development set only; V2's acceptance run has not been made yet, for the reason in section 7.

## 1. Goal and scope

V2 as confirmed by the project lead on 2026-11-24: numeric questions on a single filing or on adjacent years of the same company (ratios, shares, growth rates, differences, totals).
Every number in an answer is either a number in the source text or a number computed by the program whose inputs can be traced to cited chunks. Cross-company comparison is left to V3.

What this stage has to achieve: the compute tool wired into the fixed pipeline; the V2 test set built; the obvious problems fixed on the development set; the acceptance run prepared.

## 2. Completion status and deliverables

| Item | Status |
|---|---|
| `compute` wired into the fixed pipeline (the model gives inputs and expression, the program computes, the validator recomputes) | Implemented, verified on the development set |
| Units and periods of inputs (percentages, percentage points, negatives in parentheses, quarterly columns) | Implemented, verified on the development set; negatives in parentheses occurred on 5 questions only |
| The three primary statements guaranteed to be in the context; filing located by the date in the question | Implemented, verified on the development set |
| XBRL used to check reference answers and the inputs the model chooses | Implemented (reference answers computed from XBRL values; `eval/check_inputs.py`) |
| Prompt: comparison and conversion allowed, metric definitions, two readings, abstention when the premise does not hold | Implemented (v0.3 → v0.4 → v0.5), verified on the development set |
| V2 test set of 88 questions (development 32, holdout 56) | Built; the holdout set has not been run |
| Acceptance tools (each metric, spot check of calculations) | Implemented |
| Acceptance run | **Not done**: 3 rounds with the current code are expected to exceed the approved $1.5; awaiting the project lead's decision |
| Citation numbers as structured output | Not done. In V2's 9 answer files and 193 question runs there was no case of a missing citation or a citation number with no chunk (`CITATION_MISSING` and `CHUNK_NOT_FOUND` both 0), so the priority is lowered |

Deliverables:

- Code: `app/orchestration/calc_stage.py`, `app/orchestration/fixed_pipeline.py`, `app/retrieval/statements.py`,
  `app/retrieval/filters.py`, `app/validation/validator.py`; configuration `v2-calc5st-k30-haiku55` (`eval/configs.py`).
- Test set: `eval/testset/v2.jsonl`, builder script `scripts/build_testset_v2.py`, notes `eval/testset/README.md`.
- Results: `ci-results` branch, `v2-baseline/`, `v2-dev/` (3 runs), `v2-dev-v1questions/`, `v2-dev-check/` (2 runs). Grades: `eval/grades/v2-dev*.json`.
- Tests: 307 pass, and the 2 that need pgvector run in CI; after the changes to the validator, still 0 of the 740 tampered samples get through.

## 3. Implementation and key choices

**Calculation takes two steps, and the arithmetic is done by the program.** The model's first reply gives only a "plan": for each input the value as written in the source, its unit and the chunk it is in, and then an expression.
The program computes the result with `compute` and sends it back, and the model's second reply writes the answer. The calculation with the program's result is attached to the answer, and the validator recomputes it
and checks that every input really is written in the chunk it cites. After seeing the result the model may ask for one more calculation (two rounds in all), and it has one chance to correct an expression the program rejects.
"The model calculates and the validator checks" was not adopted: in the baseline the model refused to calculate, and having it do mental arithmetic is exactly what is to be avoided.

**Primary statements first.** The revenue, assets and cash flows that numeric questions need are all in the three primary statements, but the statements rank low in text retrieval (every filing has them, and the question's words are not in the tables).
The income statement, balance sheet and cash-flow statement are recognised by table title (recognised in all 70 filings, not more than 2,800 tokens per filing),
and when a question is located to no more than two filings they are placed ahead of the ranked results. If a date written in the question is exactly the period-end date of a filing, that filing is located.

**Percentages are handled by the program.** An input written "85 percent" enters the expression as 0.85, and when the result's unit is written "percent" the program displays the ratio as a percentage.
An expression that contains 100 and also involves a percentage is rejected by the program outright, with the reason. The difference of two percentages uses "percentage points".

**Metric definitions are written into the prompt.** The quick ratio, capital intensity, free cash flow, effective tax rate and others each get one definition.
Without a definition, two runs of the same question gave two quick ratios (0.85 and 0.96).

**The validator no longer drops the whole set of conclusions over one problem.** Previously, as soon as the answer text contained one number that could not be traced, or one conclusion was deleted, the text was reassembled from the remaining conclusions.
Now: when the conclusions all stand and the text merely has one extra number, the model is first asked to rewrite once, and the rewrite is used only if it passes the checks; otherwise only the sentence with that number is deleted.
If a deleted conclusion merely repeated numbers from a chunk cited by another verified conclusion (commonly because a quote was copied with one digit wrong), the text is kept. A reassembled text carries the results the program computed.
A number that cannot be traced still does not appear in the final answer.

## 4. Problems and how they were solved

| Symptom and effect | Root cause and evidence | Solution | Verification after the fix |
|---|---|---|---|
| Baseline: 7 of 11 questions abstained, 2 right | the prompt said "do not calculate"; the model had listed all the inputs | the calculation step (v0.3) | the same 11 questions: 8 and 6 right |
| Computed $694.05 million (should be $105 million); computed 8,391% | a percentage converted twice: in `(100 - p) / 100` p is already 0.85; the result of `100 * a / b` is multiplied by 100 again | the program rejects such expressions and says why; the prompt states the rule | in the 6 answer files since, not one executed expression contains 100 |
| "The excerpts have no gross-margin line, cannot answer" (Boeing) | a sentence in v0.3 about "metrics that cannot be constructed" made the model give up computing it from revenue and cost | reworded: a metric that is not printed is computed from the lines that are printed | of the 5 answers since, 4 computed correctly (4.84% → 5.26%) and 1 took the wrong cost line (4.9%) |
| The answer was right, but the text was reassembled by the validator and the conclusion lost (5 times in all) | the text had one number the model had subtracted itself, or the quote of one conclusion was copied with one digit wrong; the validator reassembled the whole text under its rules | see the last paragraph of section 3 | in the last check a self-computed number occurred once, and after the rewrite the answer was complete |
| One question failed outright (schema validation did not pass) | the plan was too long and was cut off at 4,000 tokens; the parser took the first complete inner object for the reply | a reply with no `status`, or a truncated one, is requested again; the output limit for the plan is doubled | has not occurred since |
| The evidence did not enter the context, and 3 questions were answered incompletely or abstained on | the income statement ranked outside the top 30 | primary statements first | these 3 questions have been answered correctly every time since |
| On V1's questions: questions whose premise does not hold were answered; a credit-card company's "operating margin" was substituted with the pre-tax margin | v0.4 encourages answering | four changes in v0.5 | all 8 unanswerable questions abstained on; the 2 "metric not applicable" questions answered correctly |
| Computed the gross margin but said "the excerpts do not give the reason" (Johnson & Johnson) | the second step was given only the chunks cited in the plan, and the paragraph explaining the reasons was not among them | the second step is given the full context | the paragraph with the reasons is now in the context; in the last check the model wrote only one of the reasons (graded incomplete) |

**One holdout question leaked.** At the start of development a command that showed the beginning of a file printed the reference answer of v1-fb-00215. This question has been moved to the development set,
so the FinanceBench calculation questions in the holdout set went from 6 to 5, as recorded in `eval/testset/v2_moved_to_dev.json` and the version plan.
The reference answers of the other 5 have not been read.

**One correction to a grading figure.** The message of commit `e3bc08b` says the first run got "8 and 7 questions right". Re-checked under the rule "partly correct counts as wrong" it is 8 and 6,
and the grade files and this document use the latter.

## 5. Actual metrics (development set)

One grader (Claude), grading strictly against the reference answer, partly correct counts as wrong; a value within 1% of the reference or equal after rounding counts as right.
v1-fb-00283 is screened out by rule (the reference answer's method does not agree with the filing) and left out of the denominator. One round per run unless noted otherwise.

**Calculation questions**

| Run | Configuration | Questions | Right | Wrong | Abstained | Failed |
|---|---|---|---|---|---|---|
| `v2-baseline/…bfc3d7a` | V1 configuration unchanged | 11 (including 00283) | 2 | 2 | 7 | 0 |
| `v2-dev/…0600a69` rounds 1 and 2 | v0.3 | 11 (including 00283) | 8, 6 | 3, 4 | 0, 1 | 0 |
| `v2-dev/…e3bc08b` | v0.4, no primary statements | 24 | 21 | 2 | 1 | 0 |
| Same | v0.4, primary statements first | 24 | 21 | 2 | 0 | 1 |
| `v2-dev/…a3f5042` | v0.4, primary statements first, after the fixes | 31 | 31 | 0 | 0 | 0 |
| `v2-dev-check/…b37153b` | v0.5 | 15 | 13 | 2 | 0 | 0 |
| `v2-dev-check/…5662bfb` | v0.5, full context in the second step, rewrite request | 7 | 7 | 0 | 0 | 0 |

- Self-written calculation questions on the development set: 13 / 13, 12 / 13 (one was computed correctly and the result was lost when the validator reassembled the text, fixed), 20 / 20, 4 / 4, 1 / 1. They are one-step operations on the primary statements and easier than FinanceBench's questions.
- The 11 FinanceBench questions (not counting the screened one), last three runs: 11 / 11, 9 / 11, 6 / 6 (only 6 were sampled). Two runs of the same configuration vary by about 2 questions.
- Calculation inputs agree with the reference inputs: 35 / 35 (`…a3f5042`; of which XBRL values 25 / 25, statement rows 10 / 10).

**V1's questions (the original holdout set of 36 questions, now development material)**

| Run | Configuration | Fact questions right | Wrong answers | Unanswerable questions abstained |
|---|---|---|---|---|
| V1 acceptance (3 rounds) | V1 configuration | 14, 15, 15 / 21 | 4, 4, 3 / 36 | 15 / 15 |
| `v2-dev-v1questions/…fe5a844` | v0.4 | 16 / 21 | 5 / 36 | 14 / 15 |
| `v2-dev-check/…b37153b` | v0.5 (only 8 of the fact questions and 8 of the unanswerable questions run) | 6 / 8 (4 of these 8 were right under v0.4) | 2 / 16 | 8 / 8 |

v0.5 was not rerun on all 36 questions, so there is no wrong-answer rate directly comparable with V1's 0.111.

**Cost and latency**

| Item | Value |
|---|---|
| V2 model cost so far | $0.77 (budget $1.5) |
| Per calculation question (second step given only the cited chunks) | about $0.0038–0.0043, median latency 6.6 s |
| Per calculation question (second step given the full context, the current code) | about $0.0069–0.0074, median latency 12.6 s (10 questions) |
| Fact question / unanswerable question | about $0.0035 / $0.0031 |

These are all figures on the development set. The prompt was revised against 12 of its FinanceBench calculation questions and V1's questions, and they cannot be taken as what to expect on the holdout set.

## 6. Verification and reproduction

```
# Test set (needs the V1 corpus and XBRL values ingested)
FRA_DATABASE_URL=... python scripts/build_testset_v2.py
# One development run: change runs/full/request.json to the following and push to dev
#   testset eval/testset/v2.jsonl, split dev, pipelines ["v2-calc5st-k30-haiku55"]
# Grading and metrics
python eval/apply_grades.py --answers <answers.json> --grades eval/grades/<file>.json --screening eval/testset/v2_screening.json
python eval/check_inputs.py --answers <answers.json> --testset eval/testset/v2.jsonl
python eval/v2_acceptance.py --testset eval/testset/v2.jsonl --screening eval/testset/v2_screening.json --round <answers> <grades> ...
FRA_DATABASE_URL=... python eval/trace_calculations.py --answers <answers.json> --n 20
```

Representative failure cases are all in the `note` field of the grade files; by question id, the model's raw output and calculation plan can be found in the `answers_*.json` of the corresponding run.

## 7. Limits and next steps

- **The acceptance run has not been made.** With the second step changed to receive the full context, the cost per calculation question rose from about $0.004 to about $0.007.
  3 rounds of the 56 holdout questions are expected to cost $0.80–1.00; with the $0.77 already spent, V2 comes to about $1.6–1.8 in total, above the approved $1.5. The project lead needs to decide (see the conversation).
- The 5 FinanceBench calculation questions in the holdout set have not been screened under the rules yet: screening means reading the reference answers, and it is placed after the code freeze.
- The self-written questions are on the easy side, and if V2-1 (≥ 0.60) is reached on them alone it says little; at acceptance the figure is reported by source.
- One person writes the questions and one person grades, with no second person's re-check.
- The model still occasionally subtracts by itself or takes the wrong row (each seen 1–2 times); the former is caught by the validator, and the latter (taking another, similar row) the validator cannot catch, so it shows up only through `check_inputs` and spot checks.
- Cost: the two calls use the same long context, which suits prompt caching; not done, placed under V4's cost items.
- Structured output for citation numbers is not done.
