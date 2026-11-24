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
