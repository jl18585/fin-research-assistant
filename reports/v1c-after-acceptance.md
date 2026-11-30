# V1c: three things after acceptance — validation on/off comparison, deployment feasibility, the V2 baseline

Date: 2026-11-24 (UTC). Code `bfc3d7a`. V1's acceptance conclusion is in `reports/v1-acceptance.md`, and this document does not change it.

## 1. Goal and scope

Three items of work unrelated to the holdout set remained in the V1 version plan: the validation on/off comparison (requirement R5.5), the `docker compose up` feasibility check, and measuring a baseline for V2.

## 2. Completion status

| Item | Status |
|---|---|
| Validation on/off comparison (R5.5) | Done, compared offline on saved real answers, with no new model calls |
| `docker compose up` feasibility | Verified: a compose job added to CI brings up the database, runs migrations and passes the smoke check in 42 seconds; a second start (same data volume) also passes |
| V2 baseline (calculation development set, 11 questions) | Run; the 4 answered questions were read against the reference answers, no grade file written |
| Two fixes: the "31" in a date taken for a number; count tables wrongly inheriting a unit | Implemented, with tests; not re-measured on real model output |
| Citation numbers as structured output | Not done, moved into V2 (the output format changes together with wiring in `compute`) |

## 3. Implementation and key choices

- **How the validation on/off comparison is done**: every saved answer carries the model's raw output. "Validation off" is taking the raw output as is, and "validation on" is the final result on record.
  What is compared is thus the same batch of model outputs, with no random difference between two runs, and at no cost.
- **compose**: `db` (pgvector/pgvector:pg16) + `app` (python:3.11-slim, the application code). Once started, the application container runs `scripts/smoke.py`:
  migrations → ingest one small file → vectors and sentence windows → three kinds of retrieval → one correct answer passes validation and one answer with a changed number is blocked.
  The smoke check uses a deterministic test embedding model, with no network and no model key needed. The API service will be added to the same file at V4.

## 4. Problems and how they were solved

**What the validator did on real output** (all 15 rounds on the V1 corpus, 234 answers given by the model)

| Validator action | Count | Judgement |
|---|---|---|
| Whole answer blocked | 2 | both false blocks on the same question ("as of FY 2021 … in 2024"); the rule has been fixed |
| A conclusion deleted: the aircraft model number "787" taken for a number | 5 | wrong deletion, fixed (in two corrections) |
| A conclusion deleted: the quote does not agree with the source word for word | 2 | rightly blocked under the rules (the model dropped an "and" from the quote, or added "We"); the conclusions themselves are true |
| Answer text rewritten: the 31 in "December 31" taken for a number | 2 | false alarm, no content lost, fixed this time |
| A fabricated number or quote blocked | 0 | the model did not fabricate |

- Not one of the answers graded wrong by hand (11 in the 3 holdout rounds) was blocked by the validator: they are supported by the source text and err in angle of reading or completeness, which is not what the validator checks.
- So on this batch of questions **having validation on did not lower the wrong-answer rate**; before the fixes it also blocked 2 correct answers.
  Its value has so far been shown only in synthetic tests: all 740 deliberate tamperings (changed numbers, made-up quotes, swapped chunk numbers) are blocked.
- The bounds of this conclusion: under a prompt that "allows only citing the source", Haiku 5.5 hardly ever fabricates. With another model, a looser prompt, or V2's calculation questions (where the model writes formulas and inputs itself), things may differ, and it will be measured again then.

## 5. Actual metrics

| Metric | Definition | Result | Conditions |
|---|---|---|---|
| Answers changed by the validator | changes ÷ answers given by the model | 11 / 234: 9 false blocks, wrong deletions and false alarms in all, and 2 rightly blocked non-verbatim quotes | 15 rounds on the V1 corpus |
| Difference in wrong-answer rate with validation on / off | the same batch of outputs | 0 (validation blocked none of the answers graded wrong) | 3 holdout rounds |
| compose start to smoke passing | timed in CI | 42 seconds | GitHub-hosted runner, including the image build |
| V2 baseline: retrieval Recall@10 (evidence text) | calculation development set, 11 questions | BM25 1, hybrid 3, hybrid + query rewriting 6 | 1 run |
| V2 baseline: evidence within the 30-chunk context | as above | 9 / 11 | 1 round |
| V2 baseline: answered / abstained | as above | 4 / 7; of the 4 answered, 2 right and 2 wrong | 1 round, $0.031 |

Breakdown of the first row of the table: 2 whole-answer false blocks + 5 wrong deletions + 2 false-alarm rewrites = 9, plus the 2 rightly blocked, 11 answers in all, each listed in the answer files on `ci-results` (the `issues` field).

How to read the V2 baseline: all 7 abstentions give "calculation is needed and not allowed" as the reason, and most of them list the required inputs one by one. The bottleneck is "not allowed to calculate"; retrieval comes second.

## 6. Verification and reproduction

- Validation on/off comparison: the `raw_status`, `status` and `issues` fields of every `answers_*.json` under `v1/` and `v1-holdout/` on the `ci-results` branch;
  `eval/replay_validation.py` can replay any file with the current validator.
- compose: `docker compose up --build --abort-on-container-exit --exit-code-from app`; CI job `compose` (run 45434729583).
- V2 baseline: `ci-results` branch, `v2-baseline/20261124T161447Z_bfc3d7a/`.

## 7. Limits and next steps

- The two new fixes (dates, units of count tables) have unit tests only and were not re-measured on real model output.
- compose so far proves only that "database + application image + migrations + core pipeline" come up with one command; it does not include the API, the job queue or the real embedding model.
- The draft of V2's scope, test set and thresholds is written in `docs/version-plan.md`, awaiting the project lead's confirmation; how to close V1 also awaits the project lead's decision (`reports/v1-acceptance.md` section 7).
