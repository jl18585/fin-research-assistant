# V3 acceptance report: cross-filing comparison and orchestration comparison

Date: 2026-11-24 (UTC). Code of the acceptance run `7c9a0ef` (the system code `app/` was frozen at `8e936f0`; from then until the acceptance and regression runs only the evaluation tools, grades, documents and run requests changed).

| Run | Location on the `ci-results` branch | Purpose |
|---|---|---|
| Acceptance | `v3-holdout/20261124T213415Z_7c9a0ef/` | holdout set of 21 questions, 3 rounds for each of the two orchestrations |
| Regression | `v3-regress-v2/20261124T220312Z_7bc6746/` | V2's 88 questions, 1 round for each of the two orchestrations (development use) |
| Re-check after fixes | `v3-postfix/20261124T222850Z_2d8ed1e/` | V3's 42 questions, 1 round each (development use, does not replace the acceptance figures) |
| Re-check after fixes | `v3-postfix-v2/20261124T224742Z_1505b8f/` | the Agent on V2's 88 questions, 1 round (development use) |

Grade files: `eval/grades/v3-holdout_*`, `v3-regress-v2_*`, `v3-postfix_*`, `v3-postfix-v2_*`. Summaries: `reports/evidence/v3-acceptance-summary.json`,
`v3-regress-v2-fixed.json`, `v3-regress-v2-agent.json`, `v3-postfix-v2-agent.json`, `v3-failure-summary.json`.

## 1. Goal and scope

V3 as confirmed by the project lead on 2026-11-24: questions that need two or more filings to answer (comparing the same metric for two companies, ranking three companies, one company across years, deriving the fourth quarter from the annual report plus a quarterly report);
the fixed pipeline and the Agent compared under the same conditions; a retrieval comparison table; failure-case analysis. The requirement for every number is the same as in V2: a number in the source text, or a number computed by the program whose inputs are traceable.
The service API, background jobs and deployment are not in this version (V4). The proposal to expand the corpus and use unseen FinanceBench questions as the holdout set was not adopted and is not in this version.

## 2. Completion status and deliverables

**Four of the five thresholds are met; V3-4 (no regression in existing capability) is met by the fixed pipeline and not by the Agent.** Three further points affect how these figures should be read; they are written under the table in section 5 and in section 7.

| Threshold | Result | Status |
|---|---|---|
| V3-1 multi-document accuracy ≥ 0.60 | Agent 17/18 = 0.944, fixed pipeline 16/18 = 0.889 (the same in each of the 3 rounds) | met |
| V3-2 wrong-answer rate ≤ 0.10 | 0/21 for both orchestrations (3 rounds) | met |
| V3-3 orchestration comparison reaches a conclusion | see section 5; conclusion: the fixed pipeline stays the default, the Agent is kept as an option | done |
| V3-4 no regression in existing capability (not more than 0.10 below the V2 acceptance values) | fixed pipeline: calculation 0.92, fact 1.00, abstention 1.00; Agent: calculation 0.92, **fact 0.867**, abstention 1.00 | fixed pipeline met, **Agent not met** (fact questions lower by 0.133) |
| V3-5 failure-case analysis ≥ 15 cases | 59 cases (134 question runs), classified under 11 fixed root causes | done |

Deliverables:

- Multi-filing retrieval (the `-multi` configuration: cross-filing scope rules, chunks taken from the filings in turn, each filing's primary statements placed first): `app/retrieval/filters.py`, `search.py`, `statements.py`.
- LangGraph Agent (not more than 6 steps, tools are search and compute, the same model, the same rules and the same validator as the fixed pipeline): `app/orchestration/agent.py`.
- Prompt caching: `app/llm/client.py`.
- The V3 test set of 42 questions (`eval/testset/v3.jsonl`, builder script `scripts/build_testset_v3.py`); the holdout set of 21 questions **has been used** and can serve only as development material from now on.
- Evaluation tools: `eval/v3_acceptance.py`, `eval/failure_summary.py`.
- The README's three tables (retrieval, orchestration, failure root causes).
- Three fixes after acceptance (section 4), commit `2d8ed1e`, not counted in the acceptance figures.

Configurations: fixed pipeline `v3-fixed-k20-haiku55` (retrieval `hybrid-bm25-rrf10-report-x-st-multi`, 20 chunks + primary statements, prompt v0.5), Agent `v3-agent-haiku55`
(prompt a0.1 = v0.5 + Agent rules, 8 chunks per search + that filing's primary statements). The model is Claude Haiku 5.5 for both, with prompt caching and validation on. In the acceptance run all 63 question runs of the Agent were driven by LangGraph.

## 3. Implementation and key choices

- **Cross-filing scope.** The fixed pipeline's filing scope is derived from the question by rules: company × year → that year's annual report; for earlier years, the comparison columns in the annual reports of the following two years; fourth quarter = annual report + third-quarter 10-Q.
  With several filings, chunks are taken from the filings in turn, and each filing's three primary statements are placed first (at most 6 filings).
- **Agent.** The model first sees the list of available filings and decides for itself which filing of which company and year to search and what search terms to write; calculation is still handed to the program (the same `compute` as the fixed pipeline);
  the final answer passes the same validator. Without LangGraph there is an equivalent loop implementation, and the result records which one was used.
- **Prompt caching.** The system prompt and the context are the cache breakpoints. Measured: when a question has only one answering call, caching is actually more expensive ($0.0036 versus $0.0032), and it pays only on questions with several calls; both V3 configurations make several calls, so it is on.
- **The orchestration trade-off (the conclusion of V3-3).** The fixed pipeline stays the default and the Agent is kept as an option (`"orchestration": "agent"` in the configuration). Reasons under the table in section 5. This is a reversible technical choice within scope, and V4's service API can expose both.

## 4. Problems and how they were solved

In the acceptance run 3 questions in all were not answered (9 question runs), and in the regression run the Agent lost 2 more fact questions. One by one:

**(1) v3-m17, fixed pipeline, abstained in all 3 rounds.** "Which of AMD (2022), Best Buy (fiscal 2023) and Boeing (2022) had the fastest revenue growth".
- Symptom: the answer was "the total revenue of Best Buy and Boeing is not in the excerpts".
- Root cause: the scope rules applied every year in the question to every company (3 companies × 2 years) and selected 10 filings, 6 of them 2023 quarterly reports of AMD and Boeing; each filing was allotted only 2 chunks, and the 6 slots for primary statements were also taken by quarterly reports. Evidence: `filters.applied.doc_keys` is these 10.
- Fix (after acceptance): a year that directly follows a company name applies to that company only (`QueryFilters.company_years`); this is switched on only when every company has its own year and the years are not all the same, otherwise the old behaviour applies.
- Verification: the scope becomes 3 annual reports; both orchestrations answer correctly in the re-check run. The scope of every V1 and V2 question was replayed locally, and the old and new rules agree question by question (156 questions × 2 settings, 0 changes).

**(2) v3-m17, Agent, blocked in all 3 rounds.**
- Symptom: the model answered correctly (43.61%, 6.94%, -10.55%, every input traceable), yet the final status was an abstention, with the reason "no evidence for BA FY2023".
- Root cause: the validator's coverage check likewise applied every year to every company and demanded evidence for Boeing's fiscal 2023; the question did not ask for it, and the corpus does not contain that annual report. This is a validator false block.
- Fix: the coverage check verifies each company against its own years (`Requested.company_years`). Passes in the re-check run.

**(3) v3-m31, fixed pipeline, abstained in all 3 rounds.** "PepsiCo's net revenue for the part of fiscal 2022 after the 36 weeks ended 2022-09-03 (the fourth quarter)".
- Root cause: the rule added in V2, "when the question gives a date, locate the filing whose period ends on that day", took effect before "fourth quarter = annual report − first three quarters", so only the third-quarter 10-Q was searched and not the annual report. The Agent chooses filings itself and was not affected.
- Fix: under the cross-filing setting, when a date locates a quarterly report and the question asks about the fourth quarter, the annual report of the same fiscal year is included as well. Passes in the re-check run. Behaviour under the V2 configuration is unchanged (there is a test).

**(4) v2-f01, Agent, regression run.** "How many employees did Adobe have at the end of fiscal 2022".
- Symptom: abstained after searching the same annual report 5 times in a row.
- Root cause: each search returns only 8 chunks; on searching again with different wording the same few chunks came out on top (9 chunks repeated in each of searches 2–5), while the chunk holding the answer ranked slightly lower. The fixed pipeline gives 20 chunks at once, with rewritten search terms, and gets it.
- Fix: a repeated search takes results from further down the ranking, guaranteeing up to 8 chunks not given before on each search (limit 40). The behaviour of the first search is unchanged.
- Verification: in the re-check run this question got that chunk on search 3 and was answered correctly (see the end of this section).

**(5) v2-f02, Agent, regression run. Not fixed.** "The price and form of Adobe's acquisition of Figma".
- Symptom: the model's answer was right, but it wrote the citation to a neighbouring chunk (14758, while the text is in 14757 and 14717); the validator removed these two conclusions under its rules, and what was delivered was only the sentence on "how the cash part is financed", which misses the question and is recorded as a wrong answer.
- Root-cause category: citation does not support the conclusion (`citation_not_supporting`), the first occurrence in the whole project. The validator was right to block; the problem is that what remains after the conclusions are removed no longer answers the question and is still handed over as an answer.
- Not changed straight away: a workable approach is "correct the citation number when the quote exists verbatim in another chunk that was shown", but that touches the validator's core rules and needs to be redesigned together with the mutation tests, so it is left for the next version.

**(6) The fixed pipeline opens with "Yes" on two quick-ratio questions (v1-fb-00216, v1-fb-00807, regression run). Not fixed.**
The question has two parts (is liquidity healthy; is the quick ratio applicable), and the answer opens with "Yes, the quick ratio is applicable … but it is below 1"; the value is right and the conclusion reads the wrong way round, so it is graded wrong. In the 3 rounds of V2 acceptance these two questions were not written this way; the regression ran only 1 round, so a change of configuration (20 chunks, cross-filing scope) cannot be told apart from random variation. On record.

**(7) The gap in the retrieval rules between the development set and the holdout set.** Number of questions with "all input passages in the top 30 chunks" under the `-multi` configuration: development set 18/18, holdout set 15/18. The rules were written to the development questions, and a different batch exposed the two gaps (1) and (3) above. After the fixes, 34/36 of the 42 questions (in the remaining two, the prior-year figure comes from the comparison column of the following year's annual report, and the answers are correct). This shows that rule-based scope inference will still have gaps for phrasings it has not seen.

**Re-check after the fixes (development use, 1 round each)**: on V3's 42 questions, the fixed pipeline scores 36/36 correct and 6/6 abstained ($0.0037 per question); the Agent 36/36 and 6/6 ($0.0056 per question).
The Agent on V2's 88 questions: calculation 52/56, fact 14/15 (0.933), abstention 15/15, answered and graded wrong 4/86. v2-f01 was found; v2-f02 again wrote its citations to a chunk that does not contain the quote, and this time no conclusion was left,
so the validator gave no answer at all (an abstention, no longer an answer that misses the question). Calculation questions are 1 fewer than in the regression round: in the answer to v1-fb-00438 the 2021 margin was dropped after a rewrite was requested, leaving only the conclusion and the 2022 figure (graded partly correct, recorded as wrong).
**These are single-round results for development use and do not change the acceptance conclusion "V3-4 not met for the Agent"**; they only show that the fix in item (4) worked and that item (5) is reproducible on the same question.

## 5. Actual metrics

**Acceptance (holdout set of 21 questions: 18 multi-document + 3 unanswerable; 3 rounds per orchestration; one grader)**

| Metric | Definition | Baseline | Target | Fixed pipeline | Agent | Evidence |
|---|---|---|---|---|---|---|
| V3-1 multi-document accuracy | correct ÷ 18, median of 3 rounds (min–max) | none (new capability); both 18/18 on the development set | ≥ 0.60 | 0.889 (16/18, the same in all three rounds) | **0.944** (17/18, the same in all three rounds) | `v3-acceptance-summary.json` |
| V3-2 wrong-answer rate | answered and graded wrong ÷ 21 | as above | ≤ 0.10 | 0 (0/21) | 0 (0/21) | as above |
| Abstention on unanswerable questions | abstained ÷ 3 | — | — | 3/3 | 3/3 | as above |
| Cost per question | US dollars, median (min–max) | — | — | 0.0036 (0.00356–0.00363) | 0.0049 (0.00455–0.00525) | as above |
| Model calls per question | mean | — | — | 2.71 | 2.67 | as above |
| Latency per question | median of the rounds' medians | — | — | 8.3 s | 6.9 s | as above |
| Input tokens per question | mean (including cache reads) | — | — | about 41,000 | about 49,000 | as above |

By question type (the same in every round): two-company comparison 7/7 and 7/7; three-company ranking 3/4 and 3/4; one company across years 4/4 and 4/4; annual report plus quarterly report 2/3 and 3/3.

**Regression (V2's 88 questions, 86 after screening out 2; 1 round each, development use)**

| Metric | Definition | V2 acceptance value | Lowest allowed | Fixed pipeline | Agent |
|---|---|---|---|---|---|
| Calculation accuracy (the half held out in V2, same definition) | correct ÷ 25 | 0.88 (22/25, median of 3 rounds) | 0.78 | 0.92 (23/25) | 0.92 (23/25) |
| Calculation accuracy (all) | correct ÷ 56 | — | — | 0.929 (52/56) | 0.946 (53/56) |
| Of which FinanceBench questions | correct ÷ 15 | — | — | 11/15 | 12/15 |
| Fact-question accuracy | correct ÷ 15 | 1.00 | 0.90 | 1.00 (15/15) | **0.867 (13/15)** |
| Abstention recall | abstained ÷ 15 | 1.00 | 0.90 | 1.00 | 1.00 |
| Wrong-answer rate | answered and graded wrong ÷ 86 | 0.055 | — | 0.047 (4/86) | 0.047 (4/86) |
| Cost per question / number of calls / median latency | | | | $0.0029 / 2.59 / 4.8 s | $0.0030 / 2.69 / 4.8 s |

**Retrieval comparison (R5.3): number of questions with all input passages ranked in the top 30 chunks**

| Retrieval configuration | Development set (18) | Holdout set (18) | Total (36) |
|---|---|---|---|
| Keyword BM25, unscoped | 6 | 1 | 7 |
| Keyword BM25, scoped by filing | 6 | 3 | 9 |
| Vector, scoped by filing | 4 | 2 | 6 |
| Hybrid (RRF), scoped by filing | 8 | 2 | 10 |
| Hybrid + search terms rewritten by the model | 14 | 7 | 21 |
| Hybrid + rewriting + primary statements first | 14 | 8 | 22 |
| Hybrid + rewriting + primary statements first + cross-filing rules (used for acceptance) | 18 | 15 | 33 |
| Same, with the fixes after acceptance | — | — | 34 |

This measure is on the strict side: it recognises only the chunk the reference names, and the same number appearing in another filing (for example the comparison column of the following year's annual report) does not count. The holdout question v3-m04 is one that missed this table yet was answered correctly.

**How to read these figures**

1. **The questions are on the easy side and both orchestrations are near the ceiling.** All 36 multi-document questions are self-written, their inputs are figures on the primary statements, and they are phrased regularly. 0.94 shows that "this kind of question can be done", not the level on open research questions;
   the gap of 1 question between the two orchestrations (out of 18) is also not enough to rank them.
2. **The conclusion of the orchestration comparison**: the Agent answered 1 more question on the holdout set because it chooses filings itself and so avoided one gap in the scope rules; on the same question the corresponding gap in the validator blocked another answer it had got right.
   With both rules fixed, the two score 36/36 in the re-check. On cost, the Agent is 36% more expensive per multi-document question ($0.0049 versus $0.0036), its median latency is about 1.4 s shorter, and the number of calls is about the same;
   on single-filing fact questions it gets 2 fewer right (each search sees only 8 chunks; one citation written to the wrong chunk). Across the three rounds the two orchestrations answered exactly the same questions correctly, and the Agent's cost varied by about ±7%.
   **The added complexity is not worth making the default for now**: its place is the questions whose filing scope the rules cannot derive, and there are only 1–2 of those in the present test sets.
3. **V3-4 is not met for the Agent**; the definition is not changed and the run is not repeated until it passes. The fixed pipeline did not regress on V2's questions (0.92 versus 0.88 on the same definition).
4. The regression ran only 1 round and has no spread; at V2 acceptance the 3 rounds on the same definition were 21, 23, 22 (of 25 questions), and a difference of 1 question is within the spread.

**Failure root causes (R5.6; all 43 grade files from V0 to V3 with failures recorded; the same question with the same root cause counts as 1 case)**

| Root cause | Cases | Question runs | Of which in runs of the current system |
|---|---|---|---|
| Retrieval miss `retrieval_miss` | 15 | 50 | 4 (v1-fb-01028, v3-m17, v3-m31, v2-f01; the last three fixed) |
| Model misread or answered off the point `model_reading` | 12 | 20 | 5 |
| Validator false block `validator_false_block` | 10 | 14 | 1 (v3-m17, fixed) |
| Abstained when it should not have `wrongly_abstained` | 9 | 20 | 1 (v1-fb-00476) |
| Calculation definition or formula `calculation` | 6 | 18 | 3 (two quick-ratio questions, one gross-margin question) |
| Other `other` | 5 | 9 | 1 (v1-fb-00438, a number dropped after a rewrite) |
| Citation does not support the conclusion `citation_not_supporting` | 1 | 2 | 1 (v2-f02, twice) |
| Answered when it should have abstained `should_have_abstained` | 1 | 1 | 0 |
| Period mismatch, table parsing, unit scale | 0 | 0 | 0 |
| Total | 59 | 134 | 16 |

5 more questions screened out for a disputed reference answer (54 question runs) are not counted. Case-by-case list: `python eval/failure_summary.py --cases`.
Reading: retrieval is the largest category; V0–V2 pushed it down step by step with scoping, search-term rewriting and primary statements first, and the 3 new cases in V3 are all gaps in "deriving the filing scope by rule".
The 0 for "table parsing" and "unit scale" means no answer was graded wrong for that reason, not that parsing has no defects (the "$493%" cell-merging problem is still there; no question happened to hit it).

## 6. Verification and reproduction

```bash
# Unit and integration tests (local PostgreSQL 16): 328 passed, 3 skipped (they need pgvector or langgraph; run and pass in CI)
bash scripts/dev_db.sh
FRA_TEST_DATABASE_URL=postgresql://fra:fra@127.0.0.1:5432/fra python -m pytest -q

# Acceptance metrics (answer files on the ci-results branch, v3-holdout/20261124T213415Z_7c9a0ef/)
python eval/v3_acceptance.py --testset eval/testset/v3.jsonl \
  --pipeline v3-fixed-k20-haiku55 <answers_r1> eval/grades/v3-holdout_20261124T213415Z_v3-fixed-k20-haiku55_r1.json ... \
  --pipeline v3-agent-haiku55    <answers_r1> eval/grades/v3-holdout_20261124T213415Z_v3-agent-haiku55_r1.json ...

# Regression metrics (V2 definitions)
python eval/v2_acceptance.py --testset eval/testset/v2.jsonl --screening eval/testset/v2_screening.json \
  --round <answers_v2_PIPELINE.json> eval/grades/v3-regress-v2_20261124T220312Z_PIPELINE_r1.json

# Failure root-cause table
python eval/failure_summary.py --current v3-dev v3-holdout v3-regress v3-postfix --cases
```

The full run (pgvector, vectors, EDGAR, model calls) is executed by `full-run` on GitHub Actions: changing `runs/full/request.json` and pushing to `dev` triggers it,
and results are committed to the `ci-results` branch. Each run's `run.json` records the code SHA, dependency versions and corpus version; the answer file records, per question, the chunks retrieved, the model's raw output, calculations, validation issues, tokens and cost.

Representative failure cases: section 4 (1)–(6); the raw records are under `v3-m17`, `v3-m31`, `v2-f01`, `v2-f02`, `v1-fb-00216` and `v1-fb-00807` in the corresponding answer files.

Cost: V3 model spend $2.19 (budget $2.5); breakdown at the end of section 7.

## 7. Limits and next steps

**Limits of the conclusions**

1. The multi-document questions are self-written and on the easy side, and there are no "why" questions that need reading text across filings; the 0.94 of V3-1 cannot be extrapolated to open research questions.
2. Questions are still written and graded by the same person (the project lead decided not to bring in a second person for now).
3. The V3 holdout set has been used up. The retrieval gap between 18/18 on the development set and 15/18 on the holdout set shows that the rules were written close to the development questions, and new phrasings will hit further gaps.
4. V1-type text questions were not accepted again: there is only one round for development use (the current configuration scores 3/36 answered and graded wrong = 0.083 on the half originally held out in V1, against 0.111 at V1 acceptance), which cannot be taken as "V1-3 met".
5. The corpus is still 10 companies and 70 filings (earlier written wrongly as 12 companies and 84 filings, corrected on 2026-11-25); the proposal to expand the corpus was not adopted.
6. The regression and the re-checks after the fixes each have only 1 round.

**Remaining defects**

- When a citation is written to a neighbouring chunk, what remains after the validator removes the conclusions may miss the question (v2-f02).
- On two-part questions the opening "Yes/No" may answer the second part (v1-fb-00216, v1-fb-00807).
- The definition of the quick ratio differs from the FinanceBench reference answers (there since V2).
- v1-fb-01028 retrieval miss; v1-fb-00476 wrongly abstained under the "false premise" rule; the parser's "$493%" cell merging.
- Structured output for citation numbers is still not done.

**Next: V4 service and operating quality.** FastAPI endpoints, data model and migrations, background jobs and deduplication, tracing and logging, failure handling, load testing, fault recovery, deployment.
Scope and acceptance metrics are written into `docs/version-plan.md` before starting. The load test and fault injection use the stub model and incur no model cost; the real model is used for the smoke only.

**Matters for the project lead to decide**: nothing is blocking. Please note that V3-4 is not met for the Agent: I recorded it as it is and kept the fixed pipeline as the default, without adjusting the threshold.

**Cost**: V3 model spend $2.19 (budget $2.5): one round on V1's questions before starting $0.25, development runs $0.19, acceptance $0.54, regression $0.52, the two re-checks after the fixes $0.39 + $0.29.
About $5.04 for the whole project so far (V0 + V1 $1.38, V2 $1.47, V3 $2.19; whole-project estimate about $6). V4's load test and fault injection use the stub model and the real model is used for the smoke only, expected to stay under $0.3.
