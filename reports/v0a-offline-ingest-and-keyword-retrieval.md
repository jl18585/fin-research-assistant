# V0a delivery report: parsing, ingest and keyword retrieval on real filings

Date: 2026-11-23 (US Eastern). Code: branch `dev`, `4870c5b`. Run record: `20261124T010502Z_4870c5b`.

V0's acceptance conditions are in `docs/version-plan.md`. This report covers the part of V0 that needs no model; V0 as a whole is **not yet accepted**,
for the reasons in sections 2 and 7.

## 1. Goal and scope

The first run on real filings. The question to answer: for the four high-risk parts — tables, unit captions, page numbers and periods — what actually goes wrong on real 10-Ks.

Promised this time: for 3 FinanceBench 10-K PDFs, parsing → chunking → PostgreSQL ingest → full-text search → Recall evaluation, run with one command from an empty database, with results traceable to a commit.

Not included this time: vector and hybrid retrieval, model generation, answer evaluation, the 10-Q HTML path.

## 2. Completion status and deliverables

| V0 acceptance item | Status | Notes |
|---|---|---|
| V0-1 the whole pipeline in one command | partial | `scripts/run_v0_offline.sh` runs from an empty database to retrieval evaluation; the generation and validation steps are not connected; run on the development machine only, not verified on another fresh machine |
| V0-2 all 4 filings parsed and ingested | partial | 3 / 3 PDFs ingested, 0 parse failures; the 4th (the 10-Q HTML) could not be fetched, EDGAR being unreachable from the development machine |
| V0-3 a sample of 10 tables: none cut apart, ≥ 9 with a unit | **fail** | 1 of the 10 is cut apart; units 9 / 9 (the 10th is a percentage table with no unit in the source) |
| V0-4 page numbers match FinanceBench evidence pages | pass | 23 / 23 evidence items align; FinanceBench counts from 0, this database from 1 |
| V0-5 repeat ingest adds no rows | pass | on the second pass all 3 are skipped; 3 document rows and 1162 chunk rows unchanged |
| V0-6 results traceable | partial | commit, test-set sha256, corpus version and retrieval configuration are written to `eval_runs`; model version and embedding-model version not yet there |
| V0-7 every answer passes the validator | not started | there is no generation step |
| V0-8 Recall@10, accuracy, abstention rate, latency, tokens | partial | only the Recall and retrieval latency of keyword retrieval |
| V0-9 20 questions checked one by one, failures attributed | partial | attribution done only for the questions retrieval missed |

Deliverables:

- Code: `app/ingest/pdf_parser.py`, `tables.py`, `pipeline.py`; `app/db/` (migrations, client); `app/retrieval/keyword.py`; `eval/run_retrieval_eval.py`; 5 scripts under `scripts/`.
- Data: `corpus/v0.json` (the source, pinned commit and sha256 of the 3 filings); `eval/testset/v0.jsonl` (20 questions).
- Result file (Drive `fin-research-assistant/results/`): `v0_offline_20261124T010502Z_4870c5b.tar.gz`, sha256 `d1133d62…754c81`, containing the ingest statistics, the page alignment, three sets of retrieval results and the sampled text of 10 tables.
- Tests: 195 (163 in the previous version). On this machine 195 pass (including 6 database integration tests, psql backend); CI passes on Python 3.11 / 3.13, the integration tests run once on each of the psycopg and psql backends, and the pgvector 0.8.7 migration actually executes successfully.

## 3. Implementation and key choices

**PDF parsing uses pdfplumber, not the PyMuPDF / Docling the plan names.** New packages cannot be installed on the development machine, and pdfplumber was already there. The tables in these three PDFs all have shaded rectangles drawn behind them, so finding tables by rectangles is workable. The comparison with PyMuPDF and Docling (R1.2) was not done and is left for an environment with outbound network.

**A table's column headers and unit mostly lie outside the table's ruled frame**, so three extra things are done for each table:

1. The short paragraph directly above the table is taken as its title.
2. The text above is placed onto the columns by horizontal coordinate, reconstructing the column headers ("December 31, 2022 | December 25, 2021").
3. The unit caption is looked for, in order, in: the title and column headers → the first rows inside the table → above the table on this page → below the table on this page → a unit declared earlier in this section. The source is recorded in `meta.unit_source`; in the last three cases a bracketed line is added to the chunk stating that the unit is inherited from elsewhere.

**Cell-merging rule**: `$`, `)` and `%` each occupying a cell of their own is the norm. When merging, two cells in the same row that both hold numbers are never merged into one column, so that the figures of two periods are not joined together.

**Database**: the schema is built complete in one go following section 4 of the plan (8 tables + `companies`), with versioned SQL migration files, without Alembic (not installed). The migrations are plain SQL and can later be executed by Alembic directly. pgvector is in a separate migration, which is skipped and reported when the server lacks the extension.

**The database client has two backends**: psycopg (for the service and CI) and the psql command line (the development machine has no Python driver at all). The SQL is written once. The psql backend does not concatenate SQL strings; parameters are passed through psql variables and psql does the escaping itself.

**Idempotent ingest**: look up by sha256 first; the document row is first written as `processing` and changed to `ready` only when the chunks are written. Rows left by a failure midway are cleaned up and redone on the next run. If the same report comes with different content, `version + 1`.

**Keyword retrieval**: the stems of the question's words are joined with OR and ranked by `ts_rank`. It has no inverse document frequency and is not BM25.

## 4. Problems and how they were solved

### 4.1 Ingest of the whole American Express filing failed

- Symptom: on the first run all 500 chunks of AmEx failed to write, with an error from `COPY`.
- Root cause: in the fonts of pages 176–183 and 248–251 (the exhibits), ligatures such as "ti" have no Unicode mapping and are extracted as `\x00`. PostgreSQL's text type cannot store NUL. Evidence: `'Sec\x00on 4. Deferral Elec\x00ons'`.
- Solution: unmapped characters are replaced with U+FFFD during parsing, and the page numbers are recorded in `parse_stats.pages_with_unmapped_glyphs`.
- Verification: 507 AmEx chunks ingested; 12 pages flagged.
- Remaining: the words on these 12 pages are mutilated ("Sec�on") and keyword search cannot find them. They are all in the exhibits; not dealt with for now.

### 4.2 Tables with alternate-row shading were split into single rows and the whole table fell into body text

- Symptom: tables on AMD's pages 75 and 78 and elsewhere were not recognised, and their numbers went into body chunks as running text. 67 candidate tables in the three filings were discarded.
- Root cause: tables of this kind shade only the odd rows. When finding tables by rectangles, each shaded row was taken as a single-row table, and the rows in between have no rectangle.
- Solution: single-row candidates with the same horizontal extent that are vertically adjacent are merged into one region, extended up and down to adjacent rows of numbers, and all rows are then re-split into columns using the column boundaries of the shaded rows.
- Verification: discarded candidates fell from 67 to 3; the second table on AMD's page 78 is restored as 7 rows by 5 columns.
- Remaining: the merged tables have two kinds of flaw, see samples 8 and 10 in 4.5.

### 4.3 Only 29 of Boeing's 105 numeric tables had a unit

- Symptom: almost none of the tables in the notes to Boeing's financial statements had a unit caption.
- Root cause: Boeing declares it once only, at the start of the notes: "(Dollars in millions, except otherwise stated)" (page 63), and the tables do not repeat it.
- Solution: a unit declaration appearing in body text becomes the default unit of the section, and later tables without a unit of their own inherit it, with `unit_source = section_default`. Two kinds of table do not inherit: tables that are all percentages; tables containing a value of ten million or more (for example 1,012,261,159 in a table of share counts).
- Verification: Boeing's numeric tables with a unit 29 → 99 / 108, 69 of them from the section default.
- Remaining: inheritance is an inference. The exceptions of "except otherwise stated" are caught only by the two kinds above. Downstream use of a `section_default` unit should carry lower trust, and it must be checked against XBRL before V2 does numeric calculation.

### 4.4 Three errors in section recognition

- "ITEM 1A. RISK FACTORS" has very small line spacing to the next paragraph and was merged into it, so the heading was not recognised → Item headings are forced into a paragraph of their own.
- Wrapped entries on Boeing's table-of-contents page were taken as body headings, making Item 5 the first section of the document → a page with 3 or more lines of "Item … page number" is judged a contents page and headings on it are not recognised.
- Two forms, "ITEM 6. [RESERVED]" and "ITEMS 10, 11, 12 and 13.", were not covered → added.

Verification: the section sequences of all three filings start at Item 1 and are in the right order (AMD 22, AmEx 19, Boeing 22). 10 chunks in all have no section, all on the cover and contents pages (pages 1–3).

### 4.5 Table spot check (V0-3)

10 tables were first drawn with seed 20261123 to find and fix problems, then 10 were drawn with seed 7 as the acceptance sample, and the code was not changed again after that draw. Below is the acceptance sample, each table compared with the original text of its page.

| # | Filing / page | Rows complete | Column headers | Unit | Remarks |
|---|---|---|---|---|---|
| 1 | Boeing p27 | yes | present | millions, from the title, correct | |
| 2 | AmEx p72 | yes | present | billions, from the title, correct | |
| 3 | Boeing p80 | yes | present | millions, section default, correct | |
| 4 | AMD p72 | yes | partial | millions, inside the table, correct | two columns with different units (millions of dollars, years), both kept inside the table |
| 5 | AMD p81 | yes | present | millions (share counts), correct | |
| 6 | AMD p86 | yes | present | millions, correct | |
| 7 | Boeing p62 | yes | present | millions, correct | |
| 8 | AMD p75 | yes | in the first row of the table | millions, inside the table, correct | alternate-row shading; one extra empty column, and the headers are split between the title and the first row |
| 9 | Boeing p116 | **no** | none | not applicable (percentages) | these 3 rows are the lower half of the preceding segment-revenue table, cut off as a table of their own with no year headers |
| 10 | AmEx p123 | yes | inside the table | millions, inside the table, correct | alternate-row shading; a sentence of body text above the table was drawn in and became its first row |

Result: not cut apart 9 / 10 where the condition is 10 / 10, **fail**. Units 9 / 9.

Root cause of sample 9: there is a gap between the two parts of one table, and they became two tables when tables were found. The repair is to merge adjacent tables that have the same horizontal extent, no text between them and no column headers on the lower part. It was not done this time.

### 4.6 Attribution of retrieval misses

See the notes after the table in section 5.

## 5. Actual metrics

Run conditions: development machine (2 cores, 7 GB), PostgreSQL 16.15, Python 3.13.18, pdfplumber 0.11.10, code `4870c5b`, no uncommitted changes in the working tree.

**Ingest**

| Metric | AMD | AmEx | Boeing | Total |
|---|---|---|---|---|
| Pages | 121 | 260 | 190 | 571 |
| Chunks | 281 | 507 | 374 | 1162 |
| Of which table chunks | 61 | 109 | 108 | 278 |
| Numeric tables with a unit / numeric tables | 53 / 56 | 92 / 101 | 99 / 108 | 244 / 265 |
| Tables with reconstructed column headers / tables | 55 / 61 | 78 / 109 | 94 / 108 | 227 / 278 |
| Parse failures | 0 | 0 | 0 | 0 |
| Time to parse and ingest (s) | 20.9 | 39.5 | 26.5 | 86.9 |

"With a unit" and "with column headers" are the program's own counts and do not mean correct. Correctness rests only on the hand check of the 10 tables in 4.5.

**Page alignment (V0-4)**: all 23 FinanceBench evidence items on these three filings match best at "evidence page number + 1"; the lowest share of the words of the full evidence text covered by this database on that page is 0.962.

**Keyword retrieval**, `eval/testset/v0.jsonl`, 15 answerable questions (8 fact, 7 reading a figure from a table). Recall@k = the share of questions for which at least one of the top k chunks falls on a reference evidence page.

| Configuration | Recall@5 | Recall@10 | Recall@20 | Fact questions @10 | Table questions @10 | Where the evidence is |
|---|---|---|---|---|---|---|
| No filter | 8 / 15 = 0.533 | 9 / 15 = 0.600 | 10 / 15 = 0.667 | 4 / 8 | 5 / 7 | `retrieval_v0_keyword-nofilter.json` |
| Company + fiscal-year filter | 8 / 15 = 0.533 | 9 / 15 = 0.600 | 12 / 15 = 0.800 | 3 / 8 | 6 / 7 | `…keyword-filtered.json` |
| Filtered, no length normalisation | 9 / 15 = 0.600 | 10 / 15 = 0.667 | 12 / 15 = 0.800 | 3 / 8 | 7 / 7 | `…keyword-filtered-norm0.json` |

Median retrieval latency per question 46–48 ms (through a psql subprocess, including process start-up). There is no target: V0-8 is measurement only.

What these figures mean:

- With 15 questions, one question is 6.7 percentage points. The rows differ by 1 question, and it cannot be said which configuration is better.
- What can be established is the order of magnitude: with keyword retrieval used alone, thirty to forty percent of the questions have no evidence in the top 10 results, and fact questions do especially badly. This is the baseline, and also the case for needing vector retrieval.
- Filtering raises Recall@20 from 10 to 12 questions, but at the same time makes one question impossible to retrieve at all (see below).

The 6 questions that do not make the top 10 under the filtered configuration:

| Question | Best rank of the evidence | Attribution |
|---|---|---|
| v0-f08 Boeing's production forecast for FY2023 | none, 0 results | **period mismatch**: the year in the question is 2023 and the filter requires the filing's fiscal year to be 2023, while the answer is in the FY2022 10-K. The filter excluded the only relevant filing |
| v0-f03 AMD's customer concentration | not in the top 20 | retrieval miss: the question says "customer concentration", the source says "one customer accounted for 16%", and the words do not overlap |
| v0-f06 Boeing's major litigation | not in the top 20 | retrieval miss: as above, the source gives the specific names of the accidents |
| v0-f02 reasons for AMD's revenue change | 18 | ranking: `ts_rank` has no inverse document frequency, so words found everywhere such as "AMD" and "revenue" weigh the same as rare words |
| v0-f05 AmEx's operating regions | 15 | ranking, as above |
| v0-t01 AMD's total assets | 20 | ranking: the balance-sheet chunk is long and is pushed down by length normalisation; without normalisation it ranks in the top 10 |

What v0-f08 exposes is a design problem, not only a retrieval problem: the year in a question may mean "the year things happened" or "which report". The filter and the validator's abstention check currently both take it as the latter. In the V1 corpus, where each company has several years, this problem will be more common.

The 5 unanswerable questions: under the filtered configuration 2 return 0 results (the period or form type is not in the database), and the other 3 return 20 irrelevant chunks as usual. Whether these 3 are abstained on depends on the generation and validation steps and cannot be measured at present.

## 6. Verification and reproduction

```bash
bash scripts/dev_db.sh reset                      # local PostgreSQL, empty database
git clone --filter=blob:none --no-checkout https://github.com/patronus-ai/financebench /path/to/financebench
bash scripts/run_v0_offline.sh /path/to/data --financebench /path/to/financebench
python scripts/sample_tables.py --raw /path/to/data/raw --n 10 --seed 7 > tables_sample_seed7.md
FRA_TEST_DATABASE_URL=postgresql://fra:fra@127.0.0.1:5432/fra python -m pytest -q
```

Without a local clone, `fetch_corpus.py` downloads from raw.githubusercontent.com at the pinned commit. This path has not been run.

Dependencies: `pdfplumber`; `psycopg` (optional; without it the psql command line is used).

## 7. Limits and next steps

**Not verified or not done**

- Vector retrieval, hybrid retrieval, generation and answer validation have none of them been run on real data.
- There is no code for the 10-Q HTML path. The online-download branch of `fetch_corpus.py` has not been run.
- No comparison with PyMuPDF / Docling.
- The "with a unit" and "with column headers" counts have been checked on 10 tables only.
- A table that spans pages is split by page, and the later pages have no column headers. Their number was not counted.
- A chunk's token count is still a regex approximation.
- All 20 questions of the test set are a development set; I wrote the table questions and the unanswerable questions myself and checked the reference answers against the source myself, with no second person's re-check.

**Known defects**

1. One table split in two by a gap (4.5, sample 9).
2. After merging, an alternate-row-shaded table may draw in the body text above it or gain an empty column (4.5, samples 8 and 10).
   (Correction, 2026-11-23: the original text here also said "a '—' is lost in one table on AMD's page 78". On re-checking, the PDF's text layer has no character at that position; it was not caused by parsing.)
3. Complex multi-level column headers are only partly reconstructed (AmEx 78 / 109).
4. The fiscal-year filter can exclude the filing that holds the answer (v0-f08).

**Next (the rest of V0)**

1. Fix items 1 and 2 and draw a new sample to accept V0-3.
2. Run the full pipeline in GitHub Actions: it has outbound network, can install PyMuPDF, the embedding model and pgvector, and can reach EDGAR. That removes the dependence on the development machine's network settings and on Colab's browser login.
3. Vector retrieval (bge-small-en-v1.5, 384 dimensions, migration ready) and RRF hybrid retrieval, compared with this report's baseline on the same test set.
4. The fixed-pipeline orchestration connected to the validator; run the 20 questions once the model is settled.

**For the project lead to decide**

- The model for generation and the cost cap. Options and estimates are in the conversation.
- The repository needs two Actions secrets before CI can fetch EDGAR data and call the model: `SEC_USER_AGENT` and the model's API key. The project lead needs to add them personally.
