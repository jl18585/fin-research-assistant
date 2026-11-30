# V0 acceptance report: the 20-question end-to-end run and the question-by-question check

Date: 2026-11-23 (US Eastern). Code of the generation runs: `e302a2d` (the first), `29db334` (the second, two configurations).
The two earlier reports: `v0a-offline-ingest-and-keyword-retrieval.md`, `v0b-html-vector-hybrid-pipeline.md`. This report covers only the generation step and the acceptance conclusion.

## 1. Goal and scope

V0's user task: ask one factual question about a small number of real filings and get an answer with citations, or an abstention that gives its reason.
This time the last stretch is completed: generation by Claude Haiku 5.5 → validation → results stored in the database, and a hand check of the 20 questions one by one.

## 2. Acceptance conclusion

| # | Condition | Conclusion | Evidence |
|---|---|---|---|
| V0-1 | The whole pipeline in one command in a fresh environment | pass, with one difference from what was set | `scripts/run_v0.sh` runs from an empty database to answers stored in the database on a fresh Actions runner. **The difference**: the results are committed by the workflow to the repository's `ci-results` branch, not to Drive; the copy on Drive was uploaded by me afterwards |
| V0-2 | 4 filings parsed and ingested | pass | 4 / 4, 0 failures (V0b) |
| V0-3 | A sample of 10 tables | pass (third sample) | over three samples, cut apart 1 / 0 / 0, unit errors 0 / 2 / 1 (V0b 4.1) |
| V0-4 | Page alignment | pass | 23 / 23 |
| V0-5 | Repeat ingest adds nothing | pass | checked automatically on every run |
| V0-6 | Results traceable | pass | every result file carries the commit, configuration name and parameters, corpus version, test-set sha256, model name, embedding model and version, and prompt version |
| V0-7 | Every answer passes the validator | pass | 3 rounds × 20 questions; of the 60 results 57 went through the validator and 3 are direct abstentions on empty retrieval |
| V0-8 | Metrics (measurement only) | measured | section 5 |
| V0-9 | 20 questions checked by hand one by one, failures attributed | done | 3 grade files under `eval/grades/`; I am the only grader, with no second person's re-check |

**Conclusion: V0's conditions are satisfied, with the "results saved to Drive" of V0-1 satisfied in a different way that needs the project lead's approval (section 8).**

This conclusion means only so much: what V0 proves is that the pipeline runs end to end, is traceable and can surface problems. It does not show that the system is accurate.
Of the 20 questions, only 3–4 fact questions were answered correctly.

## 3. Completion status and deliverables

- Verified: the fixed pipeline runs on the real model; answers and citations are written to `answers` and `citations`; `eval/run_eval.py` produces results in one command and writes them to `eval_runs`.
- New code: `eval/apply_grades.py` (merges hand grades and computes the metrics), `eval/replay_validation.py` (reruns parsing and validation on saved model replies without calling the model),
  `scripts/check_model_access.py` (checks the key with one tiny call at the start of a run).
- Grade files: `eval/grades/v0_20261124T030141Z_fixed-hybrid-haiku55.json`, `…T031419Z_fixed-hybrid-haiku55.json`, `…T031419Z_fixed-hybridrrf10-haiku55.json`.
- Run results: `ci-results` branch, `v0/20261124T030141Z_e302a2d/` and `v0/20261124T031419Z_29db334/`; copies in Drive `results/`.
- Tests: 248; on this machine 247 pass and 1 is skipped (it needs pgvector); all run in CI.

## 4. Problems and how they were solved

### 4.1 The key

The four earlier runs with generation all returned 401. After the project lead replaced the key, the generation run succeeded. Details in V0b 4.4 and its section 8 addition.

### 4.2 Validator false blocks: the model does not write citation numbers in a fixed way

- Symptom: in the first run, 2 of the 14 answers the model gave were blocked by the validator (v0-f02, v0-f07), with the reason "the cited chunk does not exist".
- Root cause: the prompt asks for the id of the cited chunk, and the model sometimes writes `"chunk 35"` or `"chunk-800"`, while the validator looked up the string as written instead of `35`.
  These two chunks exist, and the quotes really are in the chunks (I checked in the local database).
- First fix: accept forms such as `chunk 35`, `chunk-35` and `[35]`.
- Second run: 0 false blocks for `fixed-hybrid-haiku55`; but `fixed-hybridrrf10-haiku55` had 2 more (v0-f04, v0-t05),
  where this time the model wrote `<chunk id="282"`, or copied over the whole opening tag.
- Second fix: also accept "a tag that starts with `<chunk` and has `id=`". A string with no id is kept as written, and is blocked if it cannot be found; no guessing.
- Verification: the model was not called again for this. `eval/replay_validation.py` reran validation on the model replies saved from the three rounds: all 4 wrongly blocked answers pass, and the status of the other 56 results is unchanged. This is a replay, not a new run.
- Not solved: this is chasing the way the model writes. The same question showed four forms across runs, and the next one may appear at any time.
  V1 should switch to structured output (letting the API guarantee that a citation is one of the given numbers) rather than keep adding rules.

Over the three rounds: the model gave 42 answers and the validator blocked 4, all of them false blocks caused by the format problem above. **Not one block was for a fabricated quote or number.**
I found no fabricated quote or number in these 42 answers, so this run did not test the validator's ability to "stop bad answers", only its false blocks.

### 4.3 Retrieval hit the page but not the passage

- Symptom: v0-f02 (the reasons for AMD's revenue change) counts as a hit in the retrieval evaluation (evidence page ranked 6th), but the model said "the excerpts do not contain the MD&A revenue comparison".
- Root cause: the reference evidence is on page 43. That page is cut into 3 chunks, and the one that entered the context holds only the Item 7 heading and the opening remarks (number 94);
  the two chunks about the revenue drivers (numbers 95 and 96) did not come in.
- Effect: the Recall in the two earlier reports is computed by page and overstates. This question at least is an empty hit.
- Status: not solved. V1's retrieval evaluation switches to judging by whether the evidence text appears in the chunk.

### 4.4 When the evidence is not retrieved, the model does not abstain but "faithfully reports what the excerpts contain"

- Symptom: v0-f03 (does AMD disclose customer concentration; reference answer: yes, one customer accounts for 16%). In all three rounds the model returned the status "answered",
  with the content "the excerpts contain only a forward-looking statement and no specific percentage". v0-f05 and v0-f02 are similar.
- Root cause: two layers. The evidence was not retrieved; rule 5 of the prompt requires an abstention in this case, and the model did not comply, instead giving an answer whose citations are entirely true but which does not answer the question.
- Effect: answers of this kind pass the validator (quotes and numbers all check out) and count as "wrong answers". All the wrong answers in the three rounds are of this kind or of the kind in 4.5; none is a fabrication.
- Status: not solved. It belongs under "should have abstained and did not", to be handled in V1.

### 4.5 Two runs of the same configuration give different results

`fixed-hybrid-haiku55` was run twice, with identical retrieval results and prompt (174,087 input tokens both times).
On v0-f07 (is Boeing's business cyclical) the first run answered "the excerpts do not directly say Boeing's business as a whole is cyclical" and the second answered "yes, in part".
By my grading the former is not right and the latter is. The API does not allow the temperature to be set to 0 (see `docs/model-choice.md`).

So: **a difference of 1–2 questions between two configurations cannot be attributed to the configuration on this test set.**

### 4.6 Another parsing defect found during the check

The bulleted list on page 44 of AMD's 10-K was recognised as a two-column "table" (bullets in one column, text in the other), producing 4 table chunks that should have been body text.
The HTML parser handles this kind of layout table and the PDF parser does not. Not fixed, because I did not want to change the parser between two generation runs.

## 5. Actual metrics

Run conditions: GitHub Actions `ubuntu-latest`; corpus v0.2 (4 filings, 1294 chunks); test set `eval/testset/v0.jsonl` (20 questions, development set);
model `claude-haiku-5-5`, prompt v0.1, one call per question (not counting retries), context of the top 10 retrieved chunks; embedding model bge-small-en-v1.5.
Hand grading: I judged each question against the reference answer and the cited chunks.

| Metric | Definition | Run 1: hybrid retrieval | Run 2: hybrid retrieval | Run 2: hybrid retrieval, RRF constant 10 |
|---|---|---|---|---|
| Code | | `e302a2d` | `29db334` | `29db334` |
| Answer accuracy | graded right ÷ 15 answerable questions | 10 / 15 | 11 / 15 | 9 / 15 |
| Of which fact questions | ÷ 8 | 3 | 4 | 3 |
| Of which reading a figure from a table | ÷ 7 | 7 | 7 | 6 |
| Unanswerable questions abstained (abstention recall) | ÷ 5 | 5 | 5 | 5 |
| Abstention precision | abstentions that really are unanswerable | 5 / 8 | 5 / 6 | 5 / 8 |
| Wrong-answer rate | answered and graded wrong ÷ 20 | 2 / 20 | 3 / 20 | 3 / 20 |
| Validator blocks | the model answered and the validator turned it into an abstention | 2 (both false blocks) | 0 | 2 (both false blocks) |
| Citation support | of the answered questions, those whose citations support the conclusion | 12 / 12 | 14 / 14 | 12 / 12 |
| Automatic grading agrees with hand grading | table questions | 7 / 7 | 7 / 7 | 6 / 6 |
| Failed calls / JSON-repair retries | | 0 / 0 | 0 / 0 | 0 / 0 |
| Input / output tokens in total | 19 calls | 174,087 / 9,911 | 174,087 / 9,826 | 172,764 / 10,629 |
| Median input tokens per question | | 9,047 | 9,047 | 9,096 |
| Cost | computed from the token counts the API returns and `PRICES` | $0.0224 | $0.0223 | $0.0226 |
| Cost per successful answer | cost ÷ answered questions that passed validation | $0.0019 | $0.0016 | $0.0019 |
| Total latency per question, median / max | retrieval + model + validation | 1.9 s / 5.5 s | 1.8 s / 5.3 s | 2.4 s / 5.6 s |

Target: none; V0-8 is measurement only. V1's thresholds are to be written into `docs/version-plan.md` from these baselines before the holdout test set is run.

**Replayed** with the final handling of citation numbers (not a new run): run 1 gives 10 / 15 and wrong answers 4 / 20; the RRF-constant-10 configuration of run 2 gives 11 / 15 and wrong answers 3 / 20.
After the replay run 1's number correct is unchanged and its wrong answers go up, because the two wrongly blocked answers were themselves wrong or incomplete: the false block happened to stop them that time.

How to read this:

- **Reading figures from tables and unanswerable questions are steady**: 20 of the 21 table readings over three rounds are right, and the single failure is a false block caused by the citation-number format; all 15 unanswerable runs were abstained on.
  But I wrote these 7 table questions myself, and they all ask about conspicuous items on the main statements; they do not represent hard table questions.
- **Fact questions score only 3–4 / 8**, and the reason is almost entirely retrieval: for 3–4 of the 8 the evidence passage did not enter the context. The questions whose evidence did enter the context were all answered correctly, except those wrongly blocked and the wording issue of 4.5.
- **The differences between the three columns cannot be read as one configuration being better** (4.5). RRF constant 10 did turn v0-f06 from an abstention into a correct answer, which has a mechanism to explain it; that column's lower total is due to two false blocks and one matter of wording.
- Latency is mainly the model call; retrieval 17–33 ms, validation about 1 ms.
- The generation step has cost $0.067 so far, 1% of the confirmed budget (about $6). A few calls to check the key cost a negligible amount.

**Failure attribution** (from the grade files; 15 answerable question runs not graded right over the three rounds)

| Root cause | Count | Questions |
|---|---|---|
| Retrieval miss (including page hit but passage missed) | 10 | v0-f02 twice (the two configurations of run 2), v0-f03 three times, v0-f05 three times, v0-f06 twice (the two runs of the original configuration) |
| Validator false block (citation-number format) | 4 | v0-f02, v0-f07 (run 1); v0-f04, v0-t05 (run 2, RRF constant 10) |
| Model wording (evidence present but no conclusion drawn) | 1 | v0-f07 (run 2, RRF constant 10) |

v0-f02 in run 1 has two causes: it was wrongly blocked, and the evidence passage had not been retrieved in the first place. The grade file records the false block.

## 6. Verification and reproduction

```bash
# Full run: run v0-run by hand on the Actions page, or change runs/v0/request.json and push to dev
# Grading and metrics
python eval/apply_grades.py --answers <results directory>/answers_v0_<configuration>.json --grades eval/grades/<grade file>.json
# Replay validation on the saved model replies (needs the same chunks in the local database)
python eval/replay_validation.py --answers <results directory>/answers_v0_<configuration>.json
```

The model's temperature cannot be set, so answers from a rerun will not be word for word the same as here (4.5). The saved raw model replies are in the `raw_model_output` field of the result files.

## 7. Limits and next steps

**Limits**

- 20 questions, all a development set, and I am the only grader. On wording questions like v0-f07 another grader might give a different result.
- Retrieval Recall is computed by page and overstates (4.3).
- The validator's ability to stop fabricated content has not yet been triggered on real output (4.2).
- The result file of the first generation run does not record which chunks the model was shown for each question; it does from the second run on.

**List of defects carried into V1**

1. Retrieval is the bottleneck for fact questions; evaluation switches to passage level.
2. Citation numbers switch to structured output.
3. "Answering" instead of abstaining when evidence is insufficient (4.4).
4. Bulleted lists in PDFs taken for tables (4.6); numeric tables that need no unit given one (V0b 4.1).
5. A single run is random: comparing configurations needs repeated runs or a larger test set.

**Next: V1 factual question answering**

Following `docs/version-plan.md`: expand the corpus to 8–10 companies; build the test set and set aside a holdout set; retrieval comparison and validation on/off comparison.
Two things come first, because they decide how far every later figure can be trusted: change the retrieval evaluation to passage level; write V1's numeric thresholds into the version plan from this report's baselines.

## 8. For the project lead to decide

**Where V0-1's results are saved.** The version plan says "results saved to Drive". In practice the workflow commits the results to the repository's `ci-results` branch and I then upload a copy to Drive by hand.

- Option A (recommended): approve the current practice and change the version plan to "results are saved automatically to the `ci-results` branch, and milestone results get a copy on Drive". No extra cost; results and code are in the same repository and can be looked up by commit.
- Option B: have the workflow write to Drive directly. You would need to create a Google service account and add its credentials to the repository secrets, and I would wire it up. One more set of credentials to maintain.

Until you reply I continue under option A, which does not affect the work on V1.

**Decision (2026-11-23)**: the project lead chose option A. `docs/version-plan.md` has been changed accordingly.
