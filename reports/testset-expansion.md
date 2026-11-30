# Test-set expansion: external questions and augmentation (2026-11-25)

Code version `dev` (the commit this report is in); the versions of the external data are pinned in the scripts. Set-by-set notes are in `eval/testset/README.md`.

## 1. Goal and scope

The project lead's request: there are too few questions, so the figures are not precise enough. (1) Find 500+ questions from external sources; (2) augment the existing questions.

Background figures: the project's own three sets hold 198 questions, 99 of them held out, spread over three versions (21–56 per version). With a holdout set of 21, one question is 4.8 percentage points; and all three holdout sets have been run once and can no longer be used for acceptance.

This delivery consists of the questions, the documentation, the grading method and checks made without the model, plus one 30-question pilot to measure cost. **No new accuracy conclusion is delivered**: running these questions with the model costs more than the remaining allowance, see section 7.

## 2. Completion status and deliverables

| Deliverable | Quantity | Status |
|---|---|---|
| `eval/testset/ext_finqa.jsonl` (FinQA) | 1,824 questions: holdout 500, development 150, reserve 1,174 | converted; the checks without the model pass (locally and in CI); pilot on 30 development questions; **holdout set not run** |
| `eval/testset/ext_financebench.jsonl` (the rest of FinanceBench) | 95 questions, 72 of them about a 10-K / 10-Q | converted; the 57 PDFs are **not ingested, not verified** |
| `eval/testset/aug_v1.jsonl` (augmentation) | 1,123 rows: 960 rewordings, 137 new questions of the same forms, 26 unanswerable | generated; the scope check without the model is done; the evaluation script runs through samples of every kind with the stub model; **not run with the model** |
| Code | `scripts/build_external_finqa.py`, `scripts/build_external_financebench.py`, `scripts/augment_testset.py`; `SearchConfig.docs`; the finqa source in `scripts/fetch_corpus.py`; FinQA grading functions; `LIMIT` in `run_all.sh` | 392 tests passed, 4 skipped (locally), type check passes |

External questions total 1,919, of which 571 can serve directly as a holdout set (FinQA 500 + FinanceBench in scope 71).

## 3. Implementation and key choices

**Which external questions.** 9 public datasets were looked at. Two are used:

- FinQA: calculation questions written by professionals about pages of the annual reports of S&P 500 companies, with the calculation steps and the result, MIT licence, large. It measures "reading the tables and text of one page and calculating".
- The remaining 95 questions of the FinanceBench open sample: about whole filings, of companies not in the current corpus; the external check closest to what this system is for, but only 71 are usable, and use is limited to non-commercial purposes.

Those not used and why (TAT-QA cannot be tied to a filing; ConvFinQA is multi-turn conversation; Fin-RATE has questions written by a model, needs a model as grader, and no licence was found; four others are on Hugging Face only, which the workspace cannot reach) are listed in `eval/testset/README.md`.

**FinQA questions name their page.** FinQA asks things like "the company's … this year", which cannot be answered away from that page. So each question carries `scope_docs`, and the evaluation searches only that page (new `SearchConfig.docs`). The cost must be stated clearly: this set does **not** measure "finding the right filing among 70 reports"; that still rests on the project's own questions and FinanceBench.

**Screening rules are written before any run.** FinQA's annotation is noisy: for 165 questions (9%) the written answer and the result of the calculation steps do not agree; they are removed under rule S2, and the list is in `ext_finqa_screening.json`. The split uses a fixed seed and is stratified by the number of calculation steps.

**Grading.** Percentage questions keep the project's existing definition (within 1% or equal after rounding). FinQA does not say whether a figure is in thousands or millions, so other numeric questions are compared without units (380 thousand and 0.38 million both count as right); this rule may let through an answer with the wrong unit, and a sample needs checking by hand at acceptance.

**The augmentation has three kinds, with different purposes.**

- 960 rewordings (the company written as its ticker or with its registered name, the fiscal-year form, wrapped in a sentence a user would commonly type, lower case without the question mark, adjacent letters transposed): the reference answer is unchanged. They measure sensitivity to wording. **Rewordings are not independent samples** — the rewordings of one parent question mostly succeed or fail together, 960 rows cannot make the accuracy estimate five times as precise, and results should be reported per parent question.
- 137 new questions of the same forms: the seven forms of the self-written calculation questions applied to every company and every year the corpus allows, the answers recomputed from XBRL data, keeping the two checks of the original builder scripts (the figure must be printed in a table of that report; a figure restated in another report is not used; 28 candidates were dropped for these reasons). 80 development rows and 83 holdout rows (including the unanswerable questions below); the holdout part has not been run. These are independent new questions, but their forms were used while the system was developed, so they will be on the easy side.
- 26 unanswerable questions: companies outside the corpus, years before the corpus.

## 4. Problems and how they were solved

**(a) With the company written as its stock ticker, the system could not select the filings.**
Symptom: after the augmentation, comparing without the model "whether the system selects the same filings before and after rewording", 22 of the 161 ticker rows differ.
Root cause: all 22 rows involve Boeing. Its ticker BA has only two letters, and when the corpus was built ticker matching was switched off for it, so it was recognised by company name only.
Solution: matching for BA is switched on (`corpus/v1.json`).
Verification: rewordings select the same filings 161 / 161; the filings selected for the original 198 questions are all unchanged (replayed); no FinQA development question contains "BA" standing alone.

**(b) With the page named, the period coverage check blocked wrongly.**
Symptom: 2 of the 30 pilot questions were blocked, with the reason "no evidence retrieved for FY2016".
Root cause: this check uses the filing's own year label to decide "whether the year asked about was retrieved" and was designed for retrieval over the whole corpus; a FinQA page is labelled with the report year, while its tables hold several years of data.
Solution: the check is skipped when the caller names the filings (changed in both the fixed pipeline and the Agent).
Verification: the new test passes; **these 2 questions were not rerun** (a rerun costs money and is folded into the next development-set run).

**(c) The evaluation script could not read FinQA's evidence field.**
Symptom: in a dry run with the stub model before the paid run, the script crashed on the first question.
Root cause: the evidence field held FinQA's original list of row pointers, while the evaluation code wants a structure with the file name.
Solution: the evidence becomes "the whole document is the evidence" (one page, one document), and the original pointers are stored separately. The dry run passes on 150 questions. This step avoided wasting a paid run.

**(d) Things were seen during preparation that should not have been.**
A field check printed the reference justification of one FinanceBench holdout question (`fbx-00005`); a search command displayed the wording of 33 FinQA holdout questions (without answers).
Handling: `fbx-00005` is marked exposed and left out of holdout figures; the FinQA case is recorded in the notes. In neither case was the system changed as a result.

**(e) Not solved: misspellings.** 11 of the 146 rewordings with transposed adjacent letters fail to select the original filings, all of them with quarter or a month name misspelled. Period words are matched as written; not changed this time.

## 5. Actual metrics

| Metric | Definition | Result | Sample and conditions | Evidence |
|---|---|---|---|---|
| FinQA pages ingested | pages ingested successfully | 428 / 428, 1,593 chunks | CI, repeat ingest added nothing | `ci-results: ext-finqa-check/20261125T032331Z_5484d26` |
| Calculation figures on the page | questions for which the numbers in the reference calculation steps are found on the parsed page | 648 / 650 | development 150 + holdout 500, local | `eval/testset/README.md` |
| Evidence page in the context | questions with the evidence page in the context once the page is named | 150 / 150 | development questions, hybrid retrieval, CI | the same CI run |
| Same filings selected after rewording | rows where the rewording selects the same filings as its parent question | registered name 172/172, fiscal-year form 85/85, wrapper 198/198, lower case 198/198, ticker 161/161 (139/161 before the fix), typo 135/146 | without the model | `eval/testset/aug_v1_report.json` |
| New questions' reference filings within the selected scope | as above | 137 / 137 | without the model | as above |
| Pilot: graded right automatically | questions graded right by automatic grading / questions | 17 / 30 (7 answered and graded wrong, 6 abstained) | the first 30 FinQA development questions in id order, default fixed pipeline, Claude Haiku 5.5, one round, before fix (b) | `ci-results: ext-finqa-pilot/20261125T033346Z_221bd51` |
| Pilot: cost | total spend / questions | $0.032 / 30 = $0.0011 per question | as above | as above |
| Accuracy (external holdout sets, augmentation questions) | — | **not measured** | — | — |

The pilot's 17 / 30 cannot be taken as an accuracy: 30 questions, taken in alphabetical order of company, automatic grading only. What it shows is the direction — this system has a numeric-question accuracy of 0.88 on its own questions, and on questions from external authors the first figure seen is much lower. Of the 13 not graded right, 2 are (b), 3 have a reference whose method is arguable (for example a "rate of change from high to low" with the low as the denominator), and the rest misread the question, or the system abstained because the table states no unit while the reference expects an answer.

## 6. Verification and reproduction

```
# External questions (needs a clone of the corresponding repository at the pinned commit)
python scripts/build_external_finqa.py --finqa <FinQA clone> --check
python scripts/build_external_financebench.py --financebench <financebench clone> --check
# Augmentation (needs a database with the V1 corpus ingested)
FRA_DATABASE_URL=postgresql://.../fra_v1 python scripts/augment_testset.py --check
# Tests
python -m pytest tests/test_external_grading.py tests/test_augment.py tests/test_db_integration.py
```

Running with the model: change `runs/full/request.json` (`corpus`, `testset`, `split`, `limit`, `budget_usd`) and push to `dev`; results are published to the `ci-results` branch.

## 7. Limits and next steps

Limits:

- None of the new questions has an accuracy figure yet.
- FinQA does not measure cross-filing retrieval; grading is lenient on units; the annotation is noisy.
- Ingest of FinanceBench's 57 PDFs has not been verified (PDF parsing was last used in V0).
- Rewordings are not independent of each other; the new questions are on the easy side.
- Writing, screening and grading are still done by one person (plus the authors of the external datasets).

**(Decided: on 2026-11-25 the project lead chose plan A, whole-project cap $8.2; the execution record is in section 8.)** The options submitted at the time: the budget for running these questions with the model. The whole project stood at about $5.31, against an original estimate of about $6. Estimated from the pilot's measurement (FinQA $0.0011 per question) and earlier measurements (own corpus about $0.0035 per question), one round each:

| Item | Questions | Estimate |
|---|---|---|
| FinQA development set (for improvement, may be run twice) | 150 | $0.16 / run |
| FinQA holdout set (run once only) | 500 | $0.55 |
| FinanceBench questions in scope (run once only) | 71 | $0.25 |
| Augmentation: new questions and unanswerable questions | 163 | $0.57 |
| All rewordings | 960 | $3.3 |
| A sample of the rewordings (1–2 rows per parent question) | about 300 | $1.0 |

- Plan A (recommended): FinQA development set twice + FinQA holdout set + FinanceBench + augmentation new questions + a sample of 300 rewordings, about $2.7, whole-project cap raised to **$8.2**.
- Plan B (minimal): external questions only (FinQA development set once + holdout set + FinanceBench), about $1.0, cap **$6.4**. Gives accuracy on the external holdout sets but no figure for sensitivity to wording.
- Plan C (everything): plan A plus all the rewordings, about $5.0, cap **$10.5**.

Thresholds must also be set before the holdout runs. Recommendation: after the 150 development questions have been run and the fixes made, and before the holdout runs, the project lead decides; I will provide a draft.

Can be done without waiting for the decision: verifying the ingest of FinanceBench's 57 PDFs (costs nothing); reading the pilot questions that were misread, to see whether the prompt or the question itself is unclear.

## 8. Plan A execution record (2026-11-25, in progress)

**What is done is the development part; none of the three holdout sets has been run yet**, pending the project lead's confirmation of the thresholds (draft in `docs/version-plan.md`, "Test-set expansion: running the three holdout sets").

### 8.1 Runs and spend

| Run | Content | Result | Spend |
|---|---|---|---|
| `ext-finqa-pilot/20261125T033346Z_221bd51` | first 30 FinQA development questions | 17 right, 7 wrong, 6 abstained | $0.032 |
| `ext-finqa-dev/20261125T180443Z_ee1b5ae` | FinQA development set, 150 questions, round 1 | 105 right (0.70), 28 wrong, 17 abstained | $0.166 |
| `ext-finqa-dev/20261125T183328Z_89b7092` | the same, after the fixes from round 1 | 117 right (0.78), 21 wrong (0.14), 12 abstained | $0.160 |
| `aug-dev/20261125T191844Z_a2ebc76` | augmentation development part, 380 rows | see 8.3 | $1.142 |

Test-set expansion so far $1.50, about $6.78 for the whole project. Not yet spent: the three holdout sets about $1.02 and the wording re-check of 24 questions about $0.08, making about $7.9 in all, within the cap of $8.2.

### 8.2 Problems exposed by the FinQA development set and fixed (none specific to FinQA)

| Symptom | Root cause | Fix | Verification |
|---|---|---|---|
| The citations of 7 questions were voided: for 4 the answer was left with one irrelevant sentence, 3 became abstentions | a quote needs at least 3 tokens, and a table row with only a label and one figure such as "\| 2010 \| 3160 \|" is too short | a table row copied whole is accepted with 2 tokens | 6 of these 7 questions graded right in round 2 |
| The model wrote a number in English words ("two hundred and forty-four million") | the table is in millions, and when the computed difference was written "244" the validator did not accept it and asked for a rewrite, whereupon the model switched to words | a computed result expressed in the unit its inputs are written in counts as traceable; the rewrite prompt forbids replacing a number with words | that question graded right in round 2 |
| 2 results off by a factor of 1,000 | the inputs already carry "thousands" or "millions" units and the program converts automatically, yet the model also divided by 1000 by hand in the expression | when inputs carry a scale unit, an expression containing 1000 is sent back for rewriting | both questions graded right in round 2 |
| "Answered" was still output when every calculation had been rejected by the validator | the answer was rebuilt from the remaining minor conclusions | this case becomes an abstention | in round 1 all 7 answers of this kind were graded wrong automatically (2 of them had the right answer in words); it occurred once in round 2, as an abstention |
| When a year in the answer could not be traced, the computed result was deleted with it | the whole sentence is deleted | when the final answer contains no verified computed result, the result is put back | replay only: validation rerun on the model's raw replies saved from round 2, right 117 → 118, 147 of 150 answers unchanged. **A replay is not a new round** |
| A calculation was refused when the scale was written both in the value and in the unit ("$50 million" + "USD millions") | an error was raised even when the two agree | accepted when they agree | unit test |

Not changed: the model sometimes abstains when a figure has to be derived (about 4 of 13 cases, such as "quantity × unit price"). This is the prompt's stance of "abstain when evidence is insufficient"; changing it would affect abstention on the project's own questions, and there is no budget for a regression, so it stays and is recorded as a known limit.

Of the 33 questions not graded right in round 2, about 10 have a reference whose method is arguable or a question that does not match its answer (for example a rate of change with the later period as the denominator, or a question about 2014 when the page has only 2011–2013). Under the written rules these still count as wrong.

### 8.3 Augmentation development part (380 rows)

| Questions | Rows | Right | Wrong | Abstained |
|---|---|---|---|---|
| Rewordings (sample) | 300 | 283 | 12 | 5 |
| New questions of the same forms, answerable | 67 | 59 | 8 | 0 |
| Unanswerable | 13 | 13 (abstained) | 0 | — |

- **Sensitivity to wording is small.** Of the 280 rewordings whose parent question had been answered right, 277 are still answered right; 1 turned wrong (it gave the ratio but would not draw the conclusion) and 2 became abstentions (1 of them with quarter and revenue misspelled). 6 further rows are right after rewording where the parent had been wrong. The parents' results come from earlier code versions and the model is not deterministic, so not all of these differences are caused by the wording.
- Of the 12 wrong rows, 7 are rewordings of parents screened out back in V1 for a "disputed reference answer".
- **All 8 "wrong" new questions are problems with the references I wrote**, not system errors: 3 American Express questions, where the "revenue" taken for the reference is only a part of revenue; 5 Verizon and Boeing questions, where the reference uses net income attributable to the company and the system used consolidated net income, the two differing by 2% or more, with the question not saying which to use. Handling: the former are removed by rule (13 rows in all, 3 development and 10 holdout), and for the latter the question text states the definition (41 rows, references unchanged). The holdout part therefore goes from 83 to 73 questions. None of this involved looking at the answers of holdout questions, and the split did not change.
- This round is also the regression check, on the project's own corpus, of the validator changes in 8.2: no answer went from right to wrong or to an abstention because of the validator; 3 answers had their computed result put back.

### 8.4 Re-check and FinanceBench ingest verification (updated UTC 01:05)

- **Re-check of the 24 reworded net-margin development questions** (`aug-recheck/20261125T203206Z_fbc6a87`, $0.083): 24 / 24 graded right (12 single-company net margin, 12 two-company comparison). With "net income attributable to the company" written out, all 5 questions previously graded wrong on the definition are answered correctly.
- **FinanceBench ingest: verified** (the fourth run, `ext-financebench-check/20261125T215457Z_8607ff2`, succeeded).

  | Check | Result |
  |---|---|
  | Fetched and sha256 checked | 69 / 69 PDFs |
  | Parsed and ingested | 69 / 69, 21,622 chunks, about 25 minutes |
  | Repeat ingest | nothing added |
  | Page alignment (original page number + 1) | 122 of 123 evidence items score highest at +1; the other still has 75.5% of its evidence text at +1 and passes under the changed rule |
  | Embedding | 21,622 / 21,622 chunks, 8,177 seconds (2 hours 16 minutes); the vectors are in the cache and need not be recomputed next time |
  | Retrieval | run only on the one question marked exposed: the evidence passage is in the top 5. **The 71 holdout questions were not touched** |

  This run was not entirely free: the "query rewriting" in the hybrid retrieval configuration called the model once, $0.0001.
- Record of the four attempts: a wrong field name (stopped at the fetch step) → cancelled by me after queueing too long ahead of a paid run → page-alignment rule too strict (it required every evidence item to score highest at +1) → passed.

### 8.5 Waiting

- The three holdout sets: awaiting confirmation of the thresholds. Everything needed to run all three is in place.

Spend update: test-set expansion so far $1.58, about $6.86 for the whole project.
