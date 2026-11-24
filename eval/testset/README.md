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

- `v1_screening.json`：按两条规则筛出的题（标准答案有争议或题目缺条件），单独报告，不计入正确率和错误回答率的分母。开发集 3 题，保留集 0 题。
- `v1_answer_keys.json`：每道事实题"答案要点"的关键字串，用于检索命中的判定（V1-1）。

## v2_calculation_pool.jsonl - 17 questions (11 dev, 6 holdout)

The FinanceBench questions on the same corpus that need arithmetic (ratios, growth rates,
sums). Same split as above. They are V2's material and are not part of V1's thresholds;
retrieval on the dev half is reported for information.
