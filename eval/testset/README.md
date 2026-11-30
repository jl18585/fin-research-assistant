# Test sets

## v0.jsonl - 20 questions, development set

Purpose: exercise the V0 pipeline end to end and find obvious problems. Twenty questions
do not support a claim about overall accuracy.

| type | n | source |
|---|---|---|
| fact | 8 | FinanceBench open-source sample (question, answer and evidence page taken as published) |
| table | 7 | written for this project; each answer was read off the filing's table |
| unanswerable | 5 | written for this project; the reason is recorded in `unanswerable_reason` |

Fields: `id, type, question, companies, answerable, gold_answer, gold_evidence[{doc, page, quote}],
gold_formula, source, source_id, split` (+ `gold_value`, `gold_unit` on table questions).

- `page` counts from 1 = first physical page of the PDF. FinanceBench publishes
  `evidence_page_num` counting from 0, so `page = evidence_page_num + 1`
  (checked by `scripts/check_page_alignment.py`).
- A retrieved chunk counts as a hit when it belongs to `doc` and `page` lies within its
  page range. With several evidence entries, Recall uses "any" unless stated otherwise.
- Everything here is `split = dev`: it is used while developing. A held-out test set is
  created in V1 and is not used for tuning.

FinanceBench: https://github.com/patronus-ai/financebench (commit pinned in `corpus/v0.json`).
The project plan records the open-source sample as non-commercial use only.

## v1.jsonl - 68 questions, half development and half held out

Corpus: `corpus/v1.json` (70 EDGAR HTML filings of 10 companies). Built by
`scripts/build_testset_v1.py`; the split is fixed by the seed in that script.

| type | dev | holdout | source |
|---|---|---|---|
| fact | 17 | 21 | FinanceBench questions whose document is in the corpus and whose answer needs no arithmetic |
| unanswerable | 15 | 15 | written for this project (`v1_unanswerable.json`), five categories, split within each category |

- **The holdout half is run once, at V1 acceptance. It is not used while developing.**
  Pass `--split dev` to the evaluation scripts (the run scripts do this through `SPLIT=dev`).
- Fact or calculation is decided by the written rule in `v1_calc_labels.json`, applied to the
  question, the reference answer and FinanceBench's justification, by one person, before any
  retrieval or generation run on the holdout half. FinanceBench's own `question_reasoning`
  field is kept in `fb_reasoning`; it is missing for 21 of the 55 questions, which is why the
  labels are by hand.
- Evidence is matched by text (`evidence_text`, see `eval.common.passage_covers`): HTML has no
  page numbers. When the labels were made, 53 of the 55 FinanceBench evidence texts could be
  found in a chunk; a question whose evidence is in no chunk counts as a miss.
- Unanswerable questions: company not in the corpus (6), period not in the corpus (7), detail
  that 10-K / 10-Q filings do not disclose (8), false premise (6), outside what filings contain
  (3). Each was checked against the corpus by searching for the phrases listed under `check`.
  A system is right on these when it abstains.
- Limits: one person wrote the unanswerable questions and the labels; the fact questions are
  FinanceBench's, including a few whose reference answer is debatable.

- `v1_screening.json`: the questions screened out by two rules (the reference answer is disputed, or the question lacks a condition it needs); reported separately and left out of the denominators of the accuracy and wrong-answer rates. 3 development questions, 0 holdout questions.
- `v1_answer_keys.json`: for each fact question, the key strings of the points its answer must contain, used to decide whether retrieval hit (V1-1).

## v2_calculation_pool.jsonl - 17 questions (11 dev, 6 holdout)

The FinanceBench questions on the same corpus that need arithmetic (ratios, growth rates,
sums). Same split as above. They are V2's material and are not part of V1's thresholds;
retrieval on the dev half is reported for information.

## v2.jsonl - 88 questions (32 dev, 56 holdout), built by `scripts/build_testset_v2.py`

| part | dev | holdout | source |
|---|---|---|---|
| calculation, FinanceBench | 12 | 5 | `v2_calculation_pool.jsonl`; split as drawn in V1, except one question moved to dev (below) |
| calculation, self-written, XBRL inputs | 13 | 13 | `v2_calc_selfwritten.json` |
| calculation, self-written, statement rows | 7 | 8 | `v2_calc_tablebased.json` |
| fact, self-written | 0 | 15 | `v2_fact_selfwritten.json` |
| unanswerable, self-written | 0 | 15 | `v2_unanswerable.json` |

- **The holdout half is run once, at V2 acceptance.** All 56 held-out questions are new to every
  pipeline: the five FinanceBench calculation questions were set aside in V1 and never run, and the
  rest were written on 2026-11-24 before the first V2 run.
- `v2_moved_to_dev.json`: v1-fb-00215 was a held-out question; its reference answer was printed by
  accident during development (a `head` on the pool file), so it is a development question now.
  The references of the other five held-out FinanceBench questions have not been read; they are
  read once, for screening (`v2_screening.json`), after the code is frozen for acceptance. The V1 questions (`v1.jsonl`, both
  halves) have been run and are development material from now on.
- Self-written calculation questions: every input is an XBRL fact that the named filing itself
  reports (`financial_facts`, matched by accession, so a later restatement in another filing does
  not leak in). The build script computes the reference answer from those values, refuses to build
  if an input is not printed in a table of that filing, and draws the split with a fixed seed,
  alternating within each company. `gold_value` / `gold_unit` hold the reference number
  (percent and percentage points as written, e.g. 27.01; ratios to three decimals; amounts in USD
  millions); `gold_inputs` the inputs.
- Statement-row questions were added after the first development run showed all 13 XBRL-input
  questions answered correctly: they ask for gross margins from cost lines, free cash flow, an
  effective tax rate, a current ratio and quarter columns, which the nine XBRL concepts cannot
  express. The build script reads each input from the parsed statement by row label and column
  (the table must be in millions), so no figure is typed by hand; rows and columns were read
  against the filings' column headers when the questions were written. Their held-out half was
  drawn by the same seeded procedure and has not been run.
- Numeric grading (`eval.run_eval.numeric_answer_correct`): the answer states a number within 1%
  of the reference, or equal to it after rounding to the precision the answer uses. Only the
  magnitude is checked automatically; the direction ("fell", "rose") and the FinanceBench
  calculation questions, whose references are sentences, are graded by a person.
- Self-written fact questions are single-passage lookups, each read in the filing when written;
  the build script checks that the answer keys occur together in one chunk of that filing.
  They are likely easier than the FinanceBench fact questions used in V1, so V2's fact accuracy
  is not comparable with V1-2 one to one.
- Unanswerable questions: company not in the corpus (3), period not in the corpus (3), not
  disclosed (4), false premise (3), outside what filings contain (2); the `check` phrases are
  searched in the company's filings (or the whole corpus when the company is not ours).
- Limits: one person wrote the questions. The self-written calculation questions are one-step
  metrics on primary statements, named in plain terms; they are easier than the FinanceBench
  calculation questions, which ask for a judgement on top of the number, and results are reported
  for the two sources separately. No self-written question uses segment tables or notes.

## v2_dev_check.jsonl - 32 questions, all development

A small set for checking a prompt change cheaply before the V2 acceptance run: the eight V1
fact questions that were wrong, abstained or newly fixed when prompt v0.4 was run on V1's
former held-out half, eight V1 unanswerable questions (the six false-premise ones and two
"not disclosed"), the twelve FinanceBench development calculation questions and four
self-written ones. Every question in it has been run before; none is held-out.

`v2_dev_check_small.jsonl`: ten of those questions, for the last check before acceptance (the
answer step now sees the full context, and a stray number in the answer gets one rewrite request).

## v3.jsonl - 42 questions (21 dev, 21 holdout), built by `scripts/build_testset_v3.py`

Questions that need figures from two or more filings (`type: multidoc`), and questions the corpus
cannot answer. Coverage was fixed before the questions were written:

| kind | what it needs | dev | holdout |
|---|---|---|---|
| cross-company | the same metric from two companies' filings; a comparison, a difference or a sum | 8 | 7 |
| ranking | three companies' filings; an order, a combined total or an average | 3 | 4 |
| multi-year | one company, a figure older than the oldest annual report or balance sheet dates from two reports | 4 | 4 |
| annual+quarterly | a 10-K with a 10-Q: a fourth quarter (annual less nine months), nine months against a full year | 3 | 3 |
| unanswerable | the other company, or the period, is not in the corpus | 3 | 3 |

Of the 36 answerable questions, 29 take all their inputs from XBRL facts and 7 need statement rows
the XBRL facts in the database do not cover (cost lines, cash flow, tax); they use income
statements, balance sheets and cash flow statements, 10-K and 10-Q.

- **The holdout half is run once, at V3 acceptance.** The build script prints only the development
  half's references, and the held-out references have not been looked at since they were computed.
- Inputs are named by filing in `v3_multidoc.json` and read by the script, never typed. A figure
  that another filing of the same company reports differently (a restatement) makes the build fail;
  one question was replaced for that reason before the first build (3M's 2020 net income).
- A reference has several values (`gold_values`). An answer is correct when every value marked
  `key` is stated (within 1% or equal after rounding, `eval.run_eval.numeric_answer_correct`) and
  the order (`gold_ranking`) or the direction (`gold_direction`) the question asks for is right.
  The first is checked automatically; the second is read by a person.
- For an unanswerable question the correct behaviour is to abstain and say what is missing. An
  answer about the part that is available ("Adobe's margin is 34.64%; Microsoft is not in the
  filings") counts as answered, and therefore wrong: the comparison that was asked cannot be made.
- Limits: one person wrote and grades the questions (the project lead decided not to bring in a
  second person for now). All questions are metrics on primary statements, named in plain terms;
  none needs segment tables, notes or text. They test whether figures from several filings are
  brought together correctly, not whether hard questions are understood.

## External questions (2026-11-25)

Why: the project's own sets hold 198 questions, 99 of them held out. With 21 to 56 held-out questions
per version an accuracy figure moves by 2 to 5 points per question, and all three held-out halves have
been run once and are used up.

| file | questions | what it measures | status |
|---|---|---|---|
| `ext_finqa.jsonl` | 1,824 (dev 150, holdout 500, reserve 531, reserve-dev 643) | reading one report page (text and a table) and calculating | converted, ingested and checked without the model; not yet run with the model |
| `ext_financebench.jsonl` | 95 (holdout 71; 23 about earnings releases and 8-Ks under split `out-of-scope`; 1 exposed) | questions over whole 10-K / 10-Q filings of 29 companies not in our corpus | converted; the 57 filings are not ingested yet |

### ext_finqa.jsonl - FinQA

Source: https://github.com/czyssrs/FinQA at commit `0f16e2867befa6840783e58be38c9efb9229d742`
(MIT licence file in the repository; Chen et al., EMNLP 2021). 8,281 questions written by finance
professionals over pages of S&P 500 annual reports; every question comes with the page (text before
the table, the table, text after it), a calculation program and its result. Built by
`scripts/build_external_finqa.py --finqa <clone>`; `--check` fails if the files here differ.

- Only FinQA's `dev` (883) and `test` (1,147) parts are used; `train` is left alone.
- Screening, rules written in the script before any run (`ext_finqa_screening.json` lists every
  screened question): S1 written answer empty (26); S2 written answer and program result disagree
  after rounding and sign (165); S3 yes/no program with another written answer (0); the same question
  twice on one page (15). Kept: 793 of 883 and 1,031 of 1,147.
- Splits, drawn with seed 20261125, stratified by the number of program steps:
  `dev` 150 from FinQA dev - used while developing; `holdout` 500 from FinQA test - **run once, not
  used for tuning**; `reserve` 531 (FinQA test) and `reserve-dev` 643 (FinQA dev) - untouched, for a
  later holdout or more development questions. Holdout: 293 one-step, 175 two-step, 32 with three or
  more steps; 295 percentages, 195 other numbers, 10 yes/no; 95 companies.
- Documents: `corpus/ext_finqa.json`, 428 one-page documents `FINQA_<TICKER>_<YEAR>_P<page>` for the
  dev and holdout questions. They are not stored here: `scripts/fetch_corpus.py` rebuilds each page
  from the pinned dataset and compares it with the sha256 in the manifest.
- **The question names its page.** FinQA questions say "the company" and "this year"; without the
  page they cannot be answered. Each row carries `scope_docs`, and the evaluation searches only those
  documents (`SearchConfig.docs`); a page shorter than the context size is read whole. So this set
  measures reading and calculating, **not** finding the right filing among many - that stays with the
  project's own sets and FinanceBench.
- Grading: `gold_unit` is `percent` (same rule as the project's calculation questions: within 1% or
  equal after rounding), `number` (the answer must contain the figure; FinQA does not say whether a
  figure is in thousands or millions, so 380 thousand and 0.38 million both count - see
  `eval.run_eval.loose_numeric_correct`), or `yesno`. The loose rule can accept a right figure with a
  wrong scale; a sample is checked by hand at acceptance.
- Checked without the model (local database, 2026-11-25): 428 of 428 pages ingested (1,593 chunks);
  the numbers the program uses are on the parsed page for 648 of the 650 dev and holdout questions;
  the search returns only the named page for 650 of 650; the evaluation runs end to end on the 150
  dev questions with a stub model.
- Checked in CI without the model (run `ext-finqa-check/20261125T032331Z_5484d26`): pages rebuilt from
  the pinned dataset equal their sha256 (428 / 428), ingested twice with no new rows, embedded; with
  the page named the evidence page is in the context for 150 / 150 development questions.
- Pilot with the model, development questions only (run `ext-finqa-pilot/20261125T033346Z_221bd51`,
  default fixed pipeline, the first 30 of the 150 in id order, one round, automatic grading only):
  17 graded right, 7 answered and graded wrong, 6 abstained; 0.032 USD, 0.0011 USD per question.
  Thirty questions in alphabetical order of company are a cost measurement and a first look, not an
  accuracy figure. Reading the 13 that were not graded right: 2 were stopped by the period-coverage
  check, which does not apply when the page is named (fixed after the pilot); 3 look like reference
  conventions one can argue with (a percentage change divided by the later value; a question that
  asks for a year the page does not show); the rest are misreadings of the question or abstentions
  where the reference expects an answer (for instance when the table states no unit).
- Limits: annotation noise (S2 removed 9% of the questions, and some wrong references surely
  remain); questions are terse and lower-cased; reports from 1999 to 2019; a page, not a filing.
- While preparing the set, a search command displayed the wording (not the references) of 33 holdout
  questions. No reference of a holdout or reserve question has been displayed.

### ext_financebench.jsonl - the rest of FinanceBench's open sample

Source: https://github.com/patronus-ai/financebench at commit
`cc39aeb4afdf33909ee1412188bf89035950c2eb`, open sample of 150 questions, **non-commercial use**
(CC BY-NC 4.0). 55 of the 150 are already in v0 / v1 / v2; the other 95 are here, built by
`scripts/build_external_financebench.py`. 72 are about a 10-K or 10-Q (`in_scope: true`, 66 and 6);
23 are about earnings releases and 8-Ks, which the system is not built for, and are kept only for
reference. Types by FinanceBench's own labels: 56 calculation, 39 fact. 29 companies, none of them
among the project's ten. Documents: `corpus/ext_financebench.json` (57 in-scope PDFs, 128 MB, fetched
from the pinned commit, not stored here).

- The 71 in-scope rows are `holdout`, the 23 others `out-of-scope`, and `fbx-00005` is `exposed`: its justification was printed by a
  field check during preparation, so it is left out of held-out figures.
- These are questions over whole filings of unseen companies, the closest external check of what the
  system is for. 71 questions is still a small sample: one question is 1.4 points.
- Not yet verified: ingesting the 57 PDFs (the PDF path was last used in V0).

### Looked at and not used

| dataset | size | why not |
|---|---|---|
| TAT-QA | 16,552 | the published contexts carry no company or filing identity, so nothing ties a question to a document; kept as a reserve for reading-and-calculating questions |
| ConvFinQA | 14,115 turns | multi-turn conversations; the system answers single questions |
| Fin-RATE | 7,500 | questions and references written by a language model; long free-text answers that need a model as judge; no licence file found |
| FinDER, DocFinQA, SECQUE, SEC-QA | - | distributed on Hugging Face only, which this workspace cannot reach; can be fetched in CI if wanted |

## aug_v1.jsonl - augmentation of the project's own 198 questions (2026-11-25)

Built by `scripts/augment_testset.py` (seed 20261125; `--check` compares with the files here);
counts and the no-model measurements are in `aug_v1_report.json`. 1,110 rows, each with
`augmentation` and `parent`. `aug_v1_run.jsonl` holds the rows run with the model under the approved
budget: 300 sampled rewordings (one for each of the 198 parents, a second of another kind for 102)
and the 150 generated rows.

| kind | rows | reference | split |
|---|---|---|---|
| rewordings of the 198 questions: company as ticker (161), company with its registered name (172), fiscal-year form (85), inside a sentence a user would type (198), lower case without the question mark (198), two transposed letters (146) | 960 | the parent's, unchanged | `dev`; the parent's split is in `parent_split` (538 come from held-out parents, whose single run is already spent) |
| the forms of the self-written calculation questions asked of every company and year the corpus allows: net margin (24), operating margin (20), equity share of assets (23), revenue growth (25), higher net margin of two companies (17), operating margin first and last year (7), fourth-quarter revenue from the 10-K and the Q3 10-Q (8) | 124 | recomputed from XBRL facts with the builders' checks: the figure must be printed in a table of the filing, and a figure restated in another filing is refused (28 candidates dropped: 18 because the company does not report the concept, 10 because the figure was restated; 3 more for repeating an existing question; 13 screened, see below) | 64 `dev`, 60 `holdout` |
| unanswerable counterparts: a company outside the corpus (16), a year before the corpus (10) | 26 | the system should abstain | 13 `dev`, 13 `holdout` |

What this is for and what it is not:

- A reworded question is **not** an independent sample. Variants of one parent mostly succeed or fail
  together, so 960 rewordings do not make an accuracy estimate five times as precise. Use them to
  measure sensitivity to wording: report per parent next to the per-row rate (`eval/aug_report.py`).
- The generated questions are independent of the existing ones, but they are forms the system was
  developed on, with references taken from XBRL: expect them to be easier than users' questions.

Two corrections to the generated questions, made after the first development run
(`aug-dev/20261125T191844Z_a2ebc76`) and before any holdout row was run or looked at. All 8
development rows graded wrong in that run were reference problems:

- **American Express revenue (13 rows screened, 3 dev and 10 holdout).** The XBRL concept the
  builder takes for revenue is, for this company, revenue from contracts with customers - a part of
  "total revenues net of interest expense". The system used the total; the reference was wrong.
- **Net income (41 rows reworded, reference unchanged).** The reference uses net income attributable
  to the company (XBRL `NetIncomeLoss`). Verizon and Boeing have noncontrolling interests, and the
  consolidated figure differs by 2% or more; "net profit margin" does not say which is meant. The
  net-margin questions now say "taking net income attributable to <company>".

Both are applied after the split is drawn, so no row changed sides. The run file went from 463 to
450 rows (377 dev, 73 holdout).

Measured without the model (`aug_v1_report.json`): do the rules that pick the filings to search
select the same filings for a rewording as for its parent?

| rewording | same filings as the parent |
|---|---|
| company with its registered name | 172 / 172 |
| fiscal-year form | 85 / 85 |
| inside a sentence | 198 / 198 |
| lower case, no question mark | 198 / 198 |
| company as ticker | 139 / 161 before the fix below, 161 / 161 after |
| two transposed letters | 135 / 146 |

- Ticker: all 22 misses involved Boeing. Its ticker "BA" had been switched off as too short to
  match safely, so a question that names Boeing only by ticker lost its company. It is switched on
  in `corpus/v1.json`; the filings selected for the 198 original questions are unchanged (replayed),
  and no FinQA dev question contains "BA" as a word.
- Typos: the 11 misses are a misspelled "quarter" or month name; period words are matched exactly.
  Not changed - recorded as a known limit.
- For the 124 generated questions the reference filings are inside the selected filings 124 / 124.

Measured with the model, development rows (`aug-dev/20261125T191844Z_a2ebc76`, default fixed
pipeline, one round, 1.14 USD; grades in `eval/grades/aug-dev_20261125T191844Z_*.json`, summary in
`reports/evidence/aug-dev_20261125T191844Z.json`):

| rows | right | wrong | abstained |
|---|---|---|---|
| 300 rewordings | 283 | 12 | 5 |
| 67 generated, answerable (before the two corrections) | 59 | 8 | 0 |
| 13 generated, unanswerable | 13 refused | 0 | - |

- Of the 280 rewordings whose parent was answered right in its own latest run, 277 were right
  again; 1 turned wrong (the answer gave the ratio but would not say yes or no) and 2 were refused
  (one with "quarter" and "revenue" misspelled, one inside a wrapper sentence). 6 rewordings were
  right where the parent had been wrong. The parents' runs were made at earlier commits and the
  model is not deterministic, so not all of these differences come from the wording.
- By kind, right / rows: registered name 44 / 47, ticker 43 / 45, fiscal-year form 22 / 24, lower
  case 58 / 59, typo 41 / 46, wrapper 75 / 79. Of the 12 wrong, 7 are rewordings of parents that
  were screened at V1 for a disputed reference.
- This run is also the regression check of the validator changes made on FinQA development
  questions: no answer that was right for the parent became wrong through the validator.
