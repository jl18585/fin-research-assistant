"""Database layer, ingestion and keyword retrieval against a real PostgreSQL.

Runs only when FRA_TEST_DATABASE_URL points at a server (CI provides one).
Each test session works in its own schema, which is dropped afterwards, so a
development database is not disturbed.  The backend under test is whatever
`connect()` picks, or FRA_DB_BACKEND.
"""

import json
import os
import uuid
from urllib.parse import quote

import pytest

from app.db.client import DatabaseError, connect
from app.db.migrate import migrate
from app.ingest import pipeline
from app.ingest.chunking import Block
from app.ingest.pdf_parser import ParsedDocument
from app.ingest.pipeline import DocMeta, ingest_document
from app.llm.client import LLMError, ScriptedClient
from app.orchestration.fixed_pipeline import PipelineConfig, answer_question
from app.retrieval.embedder import HashingEmbedder
from app.retrieval.filters import QueryFilters
from app.retrieval.keyword import keyword_search, load_companies, load_documents
from app.retrieval.search import SearchConfig, search
from app.retrieval.vector import embed_missing, vector_search

URL = os.environ.get("FRA_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="FRA_TEST_DATABASE_URL not set")


@pytest.fixture(scope="module")
def db():
    schema = "t_" + uuid.uuid4().hex[:12]
    admin = connect(URL)
    admin.run_script(f"CREATE SCHEMA {schema};")
    sep = "&" if "?" in URL else "?"
    scoped = connect(URL + sep + "options=" + quote(f"-csearch_path={schema},public"))
    try:
        yield scoped
    finally:
        scoped.close()
        admin.run_script(f"DROP SCHEMA {schema} CASCADE;")
        admin.close()


@pytest.fixture(scope="module")
def migrated(db):
    report = migrate(db)
    assert "0001_init.sql" in report["applied"]
    return report


def _fake_parse(blocks):
    def parse(path, source_format):
        return ParsedDocument(n_pages=3, blocks=blocks, tables=[],
                              stats={"parser": "fake", "parser_version": "0"})
    return parse


ACME = DocMeta("ACME_2022_10K", "Acme Corp", "ACME", "10-K", 2022, "FY", "2022-12-31", "pdf",
               aliases=("Acme",))
GLBX = DocMeta("GLBX_2022_10K", "Globex Inc", "GLBX", "10-K", 2022, "FY", "2022-12-31", "pdf")

ACME_BLOCKS = [
    Block("text", "Item 1. Business", "Item 1. Business", 1),
    Block("text", "Acme sells anvils and rocket skates to coyotes. It's a \"niche\" market; margins\\costs vary.",
          "Item 1. Business", 1),
    Block("table", "(In millions)\n|  | 2022 | 2021 |\n|---|---|---|\n| Revenue | $12,500 | $11,600 |",
          "Item 8. Financial Statements", 2, meta={"unit": "millions", "numeric": True}),
    Block("text", "See accompanying notes.", "Item 8. Financial Statements", 3),
]


def test_parameters_round_trip_through_either_backend(db):
    row = db.query(
        "SELECT %(a)s::int + 1 AS x, %(t)s::text AS t, %(n)s::text AS n, %(arr)s::int[] AS arr, "
        "%(j)s::jsonb AS j, %(b)s::boolean AS b",
        {"a": 41, "t": "it's a \"test\" \\ ; -- $1 :'x'\nline2", "n": None, "arr": [1, 2, 3],
         "j": {"k": "v'\"x"}, "b": True})[0]
    assert row == {"x": 42, "t": "it's a \"test\" \\ ; -- $1 :'x'\nline2", "n": None, "arr": [1, 2, 3],
                   "j": {"k": "v'\"x"}, "b": True}


def test_errors_surface(db):
    with pytest.raises((DatabaseError, Exception)):
        db.query("SELECT * FROM no_such_table_anywhere")


def test_migrations_apply_once(db, migrated):
    again = migrate(db)
    assert again["applied"] == []
    assert "0001_init.sql" in again["already"]


def test_ingest_is_idempotent_and_versioned(db, migrated, tmp_path, monkeypatch):
    f = tmp_path / "acme.pdf"
    f.write_bytes(b"acme filing, first version")
    monkeypatch.setattr(pipeline, "_parse", _fake_parse(ACME_BLOCKS))

    first = ingest_document(db, f, ACME)
    assert first.status == "ingested" and first.n_chunks == 3      # heading+prose, table, trailing prose
    counts = db.query("SELECT (SELECT count(*) FROM documents) AS d, (SELECT count(*) FROM chunks) AS c")[0]

    second = ingest_document(db, f, ACME)
    assert second.status == "skipped_duplicate"
    assert db.query("SELECT (SELECT count(*) FROM documents) AS d, (SELECT count(*) FROM chunks) AS c")[0] == counts

    stored = db.query("SELECT text, chunk_type, meta, page_start FROM chunks ORDER BY seq")
    stored.sort(key=lambda r: r["page_start"])
    assert "It's a \"niche\" market; margins\\costs vary." in stored[0]["text"]
    assert stored[1]["chunk_type"] == "table" and stored[1]["meta"]["unit"] == "millions"

    f.write_bytes(b"acme filing, amended")                           # same report, new content
    third = ingest_document(db, f, ACME)
    assert third.status == "ingested"
    doc = db.query("SELECT version, status FROM documents WHERE doc_key = 'ACME_2022_10K'")[0]
    assert doc == {"version": 2, "status": "ready"}
    assert db.query("SELECT count(*) AS d FROM documents")[0]["d"] == counts["d"]
    assert db.query("SELECT count(*) AS c FROM chunks")[0]["c"] == counts["c"]


def test_failed_parse_is_recorded_and_can_be_retried(db, migrated, tmp_path, monkeypatch):
    f = tmp_path / "globex.pdf"
    f.write_bytes(b"globex filing")

    def boom(path, source_format):
        raise ValueError("encrypted PDF")
    monkeypatch.setattr(pipeline, "_parse", boom)
    res = ingest_document(db, f, GLBX)
    assert res.status == "failed" and "encrypted PDF" in res.error
    row = db.query("SELECT status, error FROM documents WHERE doc_key = 'GLBX_2022_10K'")[0]
    assert row["status"] == "failed" and "encrypted PDF" in row["error"]

    monkeypatch.setattr(pipeline, "_parse", _fake_parse([
        Block("text", "Globex employed approximately 4,200 full-time employees.", "Item 1. Business", 1)]))
    res = ingest_document(db, f, GLBX)
    assert res.status == "ingested" and res.n_chunks == 1
    assert db.query("SELECT status FROM documents WHERE doc_key = 'GLBX_2022_10K'")[0]["status"] == "ready"


def test_keyword_search_ranks_and_filters(db, migrated):
    companies = load_companies(db)
    assert {c.ticker for c in companies} == {"ACME", "GLBX"}
    hits = keyword_search(db, "How many employees does the company have?", k=5)
    assert hits and hits[0].doc_key == "GLBX_2022_10K" and hits[0].page_start == 1
    only_acme = keyword_search(db, "employees revenue anvils", k=5, filters=QueryFilters(tickers=["ACME"]))
    assert only_acme and {h.ticker for h in only_acme} == {"ACME"}
    assert keyword_search(db, "revenue", k=5, filters=QueryFilters(tickers=["ACME"], fiscal_years=[2019])) == []
    assert keyword_search(db, "the of and", k=5) == []                 # only stop words: no query
    assert keyword_search(db, "O'Brien's \"quoted\" | & ! (text)", k=5) == []


def test_bm25_weighs_rare_words_and_keeps_the_same_filters(db, migrated):
    # same edge cases as ts_rank
    assert keyword_search(db, "the of and", k=5, ranker="bm25") == []
    assert keyword_search(db, "O'Brien's \"quoted\" | & ! (text)", k=5, ranker="bm25") == []
    assert keyword_search(db, "revenue", k=5, ranker="bm25",
                          filters=QueryFilters(tickers=["ACME"], fiscal_years=[2019])) == []
    only_acme = keyword_search(db, "employees revenue anvils", k=5, ranker="bm25", filters=QueryFilters(tickers=["ACME"]))
    assert only_acme and {h.ticker for h in only_acme} == {"ACME"}
    scores = [h.score for h in only_acme]
    assert scores == sorted(scores, reverse=True) and all(x > 0 for x in scores)
    # "anvils" is in one chunk, "2022" only in the table: each word finds its own chunk first
    assert "anvils" in keyword_search(db, "anvils", k=1, ranker="bm25")[0].text
    assert keyword_search(db, "revenue 2021", k=1, ranker="bm25")[0].chunk_type == "table"
    with pytest.raises(ValueError):
        keyword_search(db, "revenue", ranker="tfidf")
    res = search(db, "What was Acme's revenue?", SearchConfig("keyword", ranker="bm25"), load_companies(db))
    assert res.hits and res.hits[0].ticker == "ACME"


def test_report_scope_and_rerank(db, migrated):
    docs = load_documents(db)
    assert {d.doc_key for d in docs} >= {"ACME_2022_10K", "GLBX_2022_10K"}
    only = keyword_search(db, "revenue employees anvils", k=20, ranker="bm25", filters=QueryFilters(doc_keys=["GLBX_2022_10K"]))
    assert only and {h.doc_key for h in only} == {"GLBX_2022_10K"}
    companies = load_companies(db)
    res = search(db, "What was Acme's revenue in FY2022?", SearchConfig("keyword", ranker="bm25", scope="report"), companies)
    assert res.hits and res.applied.doc_keys == ["ACME_2022_10K"] and not res.year_relaxed
    # a year the corpus does not have: fall back to the company's filings and say so
    res = search(db, "What was Acme's revenue in FY2019?", SearchConfig("keyword", ranker="bm25", scope="report"), companies)
    assert res.hits and res.year_relaxed and res.applied.tickers == ["ACME"]
    # second stage: same candidates, re-ordered by the reranker, cut to k
    cfg = SearchConfig("keyword", ranker="bm25", scope="report", k=2, rerank="overlap", rerank_candidates=10)
    res = search(db, "Does Acme sell anvils and rocket skates (2022)?", cfg, companies)
    assert len(res.hits) == 2 and "anvils" in res.hits[0].text.lower()
    assert res.hits[0].score >= res.hits[1].score and len(res.rankings["first_stage"]) >= 2


# ------------------------------------------------------------ fixed pipeline

def _reply(db, **overrides):
    table = db.query("SELECT id FROM chunks WHERE chunk_type = 'table'")[0]["id"]
    base = {"status": "answered", "answer": "Acme's revenue was $12,500 million in 2022.",
            "claims": [{"text": "Revenue was $12,500 million in 2022.", "citations": [str(table)],
                        "quote": "| Revenue | $12,500 | $11,600 |"}],
            "calculations": [], "abstain_reason": None}
    base.update(overrides)
    return base


Q = "What was Acme's revenue in 2022?"


def _ask(db, replies, question=Q, **cfg):
    import json as _json
    llm = ScriptedClient([r if isinstance(r, (str, Exception)) else _json.dumps(r) for r in replies])
    res = answer_question(db, llm, question, PipelineConfig(**cfg), load_companies(db))
    return res, llm


def test_pipeline_returns_a_verified_answer(db, migrated):
    res, llm = _ask(db, [_reply(db)])
    assert res.status == "answered" and "12,500" in res.answer and res.validated
    assert res.claims and res.model_calls == 1 and len(llm.calls) == 1
    assert res.filters["parsed"]["tickers"] == ["ACME"] and res.retrieved[0]["doc"] == "ACME_2022_10K"
    assert "<chunk id=" in llm.calls[0][1] and 'unit="millions"' in llm.calls[0][1]


def test_pipeline_with_model_written_queries_counts_that_call(db, migrated):
    cfg = SearchConfig("keyword", ranker="bm25", scope="report", expand=True)
    res, llm = _ask(db, ['{"queries": ["net sales revenue", "consolidated statements of income revenue", "Revenue was X."]}',
                         _reply(db)], search=cfg)
    assert res.status == "answered" and res.model_calls == 2 and len(llm.calls) == 2
    assert res.filters["extra_queries"][0] == "net sales revenue"
    assert res.filters["applied"]["doc_keys"] == ["ACME_2022_10K"]


def _plan(db, **calc):
    table = str(db.query("SELECT id FROM chunks WHERE chunk_type = 'table'")[0]["id"])
    base = {"id": "c1", "label": "revenue growth 2021 to 2022", "expression": "(current - prior) / prior",
            "inputs": [{"name": "current", "value": "12,500", "unit": "USD millions", "chunk_id": table},
                       {"name": "prior", "value": "11,600", "unit": "USD millions", "chunk_id": table}],
            "unit": "percent"}
    base.update(calc)
    return {"status": "calculate", "answer": "",
            "claims": [{"text": "Revenue was $12,500 million in 2022 and $11,600 million in 2021.", "citations": [table],
                        "quote": "| Revenue | $12,500 | $11,600 |"}],
            "calculations": [base], "abstain_reason": None}, table


def _final(table, text="Acme's revenue grew 7.76% from 2021 to 2022."):
    return {"status": "answered", "answer": text,
            "claims": [{"text": text, "citations": [table], "quote": "| Revenue | $12,500 | $11,600 |"}],
            "calculations": [], "abstain_reason": None}


GROWTH_Q = "By how much did Acme's revenue grow from 2021 to 2022?"


def test_pipeline_computes_what_the_model_asks_for_and_verifies_it(db, migrated):
    plan, table = _plan(db)
    res, llm = _ask(db, [plan, _final(table)], question=GROWTH_Q, prompt_version="v0.3")
    assert res.status == "answered" and "7.76%" in res.answer and not res.issues, res.issues
    assert res.model_calls == 2 and res.raw_status == "answered" and res.raw_calc_plan
    assert res.calculations[0]["display"] == "7.76%" and res.calculations[0]["id"] == "c1"
    second = llm.calls[1][1]
    assert "Computed results" in second and "c1, revenue growth 2021 to 2022 = 7.76%" in second
    assert "Never do arithmetic yourself" in llm.calls[0][0]
    # the figures the calculation used are kept as a claim with its quote
    assert any("11,600" in c["text"] for c in res.claims)


def test_a_computed_amount_and_ratio_are_accepted_as_displayed(db, migrated):
    plan, table = _plan(db, expression="current - prior", unit="USD millions", label="increase in revenue")
    plan["calculations"].append({"id": "c2", "label": "2022 revenue as a multiple of 2021", "expression": "current / prior",
                                 "inputs": plan["calculations"][0]["inputs"], "unit": "ratio"})
    text = "Acme's revenue rose by $900 million, to 1.08 times the 2021 level."
    res, llm = _ask(db, [plan, _final(table, text)], question=GROWTH_Q, prompt_version="v0.3")
    assert [c["display"] for c in res.calculations] == ["$900 million", "1.08"]
    assert res.status == "answered" and "$900 million" in res.answer and "1.08" in res.answer, res.issues
    assert not [i for i in res.issues if i["code"].startswith(("NUMBER", "CALC"))], res.issues


def test_a_result_the_model_changes_is_not_accepted(db, migrated):
    plan, table = _plan(db)
    res, _ = _ask(db, [plan, _final(table, "Acme's revenue grew 9.5% from 2021 to 2022.")],
                  question=GROWTH_Q, prompt_version="v0.3")
    assert "9.5" not in res.answer
    assert {i["code"] for i in res.issues} >= {"NUMBER_UNSUPPORTED"}


def test_an_input_that_is_not_in_the_chunk_voids_the_calculation(db, migrated):
    plan, table = _plan(db)
    plan["calculations"][0]["inputs"][1]["value"] = "10,000"            # not in the table
    res, _ = _ask(db, [plan, _final(table, "Acme's revenue grew 25% from 2021 to 2022.")],
                  question=GROWTH_Q, prompt_version="v0.3")
    assert "25%" not in res.answer and "CALC_INPUT_NOT_IN_CHUNK" in {i["code"] for i in res.issues}


def test_a_rejected_expression_gets_one_correction_then_abstains(db, migrated):
    bad, table = _plan(db, expression="__import__('os').system('true')")
    good, _ = _plan(db)
    res, llm = _ask(db, [bad, good, _final(table)], question=GROWTH_Q, prompt_version="v0.3")
    assert res.status == "answered" and res.model_calls == 3 and "rejected by the program" in llm.calls[1][1]
    res, llm = _ask(db, [bad, bad], question=GROWTH_Q, prompt_version="v0.3")
    assert res.status == "abstained" and res.issues[0]["code"] == "CALC_INVALID" and res.model_calls == 2


def test_the_model_may_ask_for_calculations_once_more(db, migrated):
    first, table = _plan(db, expression="current / prior", unit="ratio", label="wrong thing")
    second, _ = _plan(db)
    res, llm = _ask(db, [first, second, _final(table)], question=GROWTH_Q, prompt_version="v0.4")
    assert res.status == "answered" and "7.76%" in res.answer and res.model_calls == 3, res.issues
    assert [c["display"] for c in res.calculations] == ["7.76%"]            # the second list replaces the first
    assert "you may instead reply once more" in llm.calls[1][1] and "you may instead reply once more" not in llm.calls[2][1]
    res, llm = _ask(db, [first, second, second], question=GROWTH_Q, prompt_version="v0.4")
    assert res.status == "abstained" and not res.calculations and res.model_calls == 3


def test_an_untraceable_benchmark_costs_its_sentence_not_the_conclusion(db, migrated):
    plan, table = _plan(db)
    text = "Yes, revenue grew. The increase was 7.76%, well above the 3.5% typical for the industry. Growth was solid."
    final = _final(table, "Revenue grew 7.76% from 2021 to 2022.")
    final["answer"] = text                              # the claims stand; only the summary has the stray number
    res, _ = _ask(db, [plan, final], question=GROWTH_Q, prompt_version="v0.4")
    # the sentence with the stray 3.5% goes, and with it went the computed 7.76%: the verified result is put back
    assert res.status == "answered"
    assert res.answer == "Yes, revenue grew. Growth was solid. Computed: revenue growth 2021 to 2022: 7.76%."
    assert "ANSWER_NUMBER_UNSUPPORTED" in {i["code"] for i in res.issues}


def test_a_reply_cut_off_mid_object_is_asked_again_not_mistaken_for_an_answer(db, migrated):
    import json as _json
    plan, table = _plan(db)
    cut = _json.dumps(plan)[:-40]                       # ends inside the calculations: only inner objects are complete
    res, llm = _ask(db, [cut, plan, _final(table)], question=GROWTH_Q, prompt_version="v0.4")
    assert res.status == "answered" and "7.76%" in res.answer and res.model_calls == 3, res.issues
    assert "not a single valid JSON object" in llm.calls[1][1]


def test_the_answer_step_sees_the_same_excerpts_as_the_plan(db, migrated):
    plan, table = _plan(db)
    res, llm = _ask(db, [plan, _final(table)], question=GROWTH_Q, prompt_version="v0.5")
    first, second = llm.calls[0][1], llm.calls[1][1]
    assert first.count("<chunk id=") > 1 and second.count("<chunk id=") == first.count("<chunk id=")
    assert "Computed results" in second and res.status == "answered"


def test_a_stray_number_in_the_answer_gets_one_rewrite_request(db, migrated):
    plan, table = _plan(db)
    first = _final(table, "Revenue grew 7.76% from 2021 to 2022.")
    first["answer"] = "Yes. Revenue grew 7.76%, or roughly $0.9 billion more than the 3.5% the industry managed."
    rewritten = dict(first, answer="Yes. Revenue grew 7.76% from 2021 to 2022.")
    res, llm = _ask(db, [plan, first, rewritten], question=GROWTH_Q, prompt_version="v0.5")
    assert res.status == "answered" and res.answer == rewritten["answer"] and res.model_calls == 3
    assert [i["code"] for i in res.issues] == ["ANSWER_REWRITTEN_ON_REQUEST"]
    assert "A checker found numbers" in llm.calls[2][1] and "3.5%" in llm.calls[2][1]
    # a rewrite that is no better is not used: the first answer stands, without the sentence
    worse = dict(first, answer="Revenue grew 7.76%, against 4.1% for the industry.")
    res, _ = _ask(db, [plan, first, worse], question=GROWTH_Q, prompt_version="v0.5")
    # ... and the verified result that went with that sentence is put back
    assert res.answer == "Yes. Computed: revenue growth 2021 to 2022: 7.76%."
    assert "ANSWER_NUMBER_UNSUPPORTED" in {i["code"] for i in res.issues}


def test_with_caching_on_both_calls_share_the_excerpts_as_a_prefix(db, migrated):
    plan, table = _plan(db)
    res, llm = _ask(db, [plan, _final(table)], question=GROWTH_Q, prompt_version="v0.5", cache_context=True)
    assert res.status == "answered"
    first, second = llm.parts[-2], llm.parts[-1]
    assert len(first) == 2 and len(second) == 2 and first[0] == second[0] and first[0].startswith("Excerpts:")
    assert "Computed results" in second[1] and "Computed results" not in first[1]
    res, llm = _ask(db, [plan, _final(table)], question=GROWTH_Q, prompt_version="v0.5")
    assert all(len(p) == 1 for p in llm.parts)                                   # off by default


def test_older_prompts_do_not_enter_the_calculation_step(db, migrated):
    plan, _ = _plan(db)
    res, llm = _ask(db, [plan], question=GROWTH_Q, prompt_version="v0.2")
    assert (res.status, res.model_calls, res.calculations) == ("abstained", 1, []), (res.status, res.issues)


def test_pipeline_blocks_a_changed_number_and_a_made_up_quote(db, migrated):
    wrong = _reply(db, answer="Revenue was $13,500 million.")
    wrong["claims"][0]["text"] = "Revenue was $13,500 million in 2022."
    res, _ = _ask(db, [wrong])
    assert res.status == "abstained" and any(i["code"] == "NUMBER_UNSUPPORTED" for i in res.issues)

    fake = _reply(db)
    fake["claims"][0]["quote"] = "Revenue grew strongly across all regions"
    res, _ = _ask(db, [fake])
    assert res.status == "abstained" and any(i["code"] == "QUOTE_NOT_FOUND" for i in res.issues)

    ghost = _reply(db)
    ghost["claims"][0]["citations"] = ["999999999"]            # a chunk the model was never shown
    res, _ = _ask(db, [ghost])
    assert res.status == "abstained" and any(i["code"] == "CHUNK_NOT_FOUND" for i in res.issues)


def test_pipeline_repairs_one_bad_reply_then_fails_cleanly(db, migrated):
    res, llm = _ask(db, ["Sure! The revenue was high.", _reply(db)])
    assert res.status == "answered" and res.model_calls == 2
    assert "not a single valid JSON object" in llm.calls[1][1]

    res, _ = _ask(db, ["not json", "still not json"])
    assert res.status == "failed" and res.answer == "" and res.issues[0]["code"] == "OUTPUT_NOT_JSON"

    res, _ = _ask(db, [LLMError("timeout", "no reply")])
    assert res.status == "failed" and res.answer == "" and res.issues[0]["code"] == "MODEL_CALL_FAILED"


def test_pipeline_abstains_without_calling_the_model_when_nothing_matches(db, migrated):
    res, llm = _ask(db, [], question="What was Acme's revenue according to its 10-Q for the third quarter?")
    assert res.status == "abstained" and llm.calls == [] and res.model_calls == 0


def test_year_filter_is_relaxed_but_coverage_still_decides(db, migrated):
    companies = load_companies(db)
    found = search(db, "What will Acme's revenue be in 2031?", SearchConfig(), companies)
    assert found.year_relaxed and found.hits and found.applied.fiscal_years == []
    # the model answers anyway; the validator sees that no FY2031 evidence was retrieved
    res, _ = _ask(db, [_reply(db)], question="What will Acme's revenue be in 2031?")
    assert res.status == "abstained" and any(i["code"] == "MISSING_PERIOD" for i in res.issues)


def test_named_filing_is_not_subject_to_the_period_coverage_check(db, migrated):
    # a question about a year the filing's own label does not carry: over the corpus the validator abstains
    # (previous test); with the filing named by the caller the answer is judged on its citations alone
    res, _ = _ask(db, [_reply(db)], question="What will Acme's revenue be in 2031?", search=SearchConfig(docs=("ACME_2022_10K",)))
    assert not any(i["code"] == "MISSING_PERIOD" for i in res.issues)
    assert res.retrieved and {r["doc"] for r in res.retrieved} == {"ACME_2022_10K"}


def test_model_abstention_is_passed_through(db, migrated):
    res, _ = _ask(db, [{"status": "abstained", "answer": "", "claims": [], "calculations": [],
                        "abstain_reason": "headcount by country is not disclosed"}])
    assert res.status == "abstained" and "not disclosed" in res.abstain_reason and res.raw_status == "abstained"


def test_validation_can_be_switched_off_for_comparison_runs(db, migrated):
    wrong = _reply(db, answer="Revenue was $13,500 million.")
    res, _ = _ask(db, [wrong], validate=False)
    assert res.status == "answered" and "13,500" in res.answer and not res.validated


# ------------------------------------------------------- vector and hybrid search

def _has_vector(db):
    return bool(db.query("SELECT 1 AS x FROM information_schema.columns "
                         "WHERE table_name = 'chunks' AND column_name = 'embedding' "
                         "AND table_schema = current_schema()"))


def test_vector_and_hybrid_search(db, migrated):
    if not _has_vector(db):
        pytest.skip("pgvector is not available on this server")
    emb = HashingEmbedder()
    n = embed_missing(db, emb)
    assert n == db.query("SELECT count(*) AS c FROM chunks")[0]["c"] and embed_missing(db, emb) == 0
    hits = vector_search(db, emb.embed_query("anvils and rocket skates for coyotes"), k=3)
    assert hits and hits[0].doc_key == "ACME_2022_10K" and "anvils" in hits[0].text
    assert hits[0].score > hits[-1].score or len(hits) == 1
    only = vector_search(db, emb.embed_query("employees"), k=5, filters=QueryFilters(tickers=["GLBX"]))
    assert {h.ticker for h in only} == {"GLBX"}

    companies = load_companies(db)
    hybrid = search(db, "How many full-time employees does Globex have?",
                    SearchConfig(mode="hybrid", k=3), companies, emb)
    assert hybrid.hits[0].ticker == "GLBX" and set(hybrid.rankings) == {"keyword", "vector"}
    with pytest.raises(ValueError):
        search(db, "employees", SearchConfig(mode="vector"), companies, None)


def test_search_with_extra_queries(db, migrated):
    companies = load_companies(db)
    cfg = SearchConfig("keyword", ranker="bm25", scope="report", expand=True, k=5)
    with pytest.raises(ValueError):
        search(db, "What does Acme sell (2022)?", cfg, companies)
    # the question shares no word with the chunk about anvils; the extra query does
    plain = search(db, "What goods does Acme offer (2022)?", SearchConfig("keyword", ranker="bm25", scope="report", k=5), companies)
    wide = search(db, "What goods does Acme offer (2022)?", cfg, companies, expander=lambda q: ["anvils rocket skates"])
    assert wide.queries == ["anvils rocket skates"] and set(wide.rankings) == {"keyword:0", "keyword:1"}
    assert any("anvils" in h.text.lower() for h in wide.hits[:2])
    assert {h.doc_key for h in wide.hits} == {"ACME_2022_10K"} and len(wide.hits) >= len(plain.hits)
    # no extra queries (unusable model reply): same result as without expansion
    same = search(db, "What goods does Acme offer (2022)?", cfg, companies, expander=lambda q: [])
    assert [h.chunk_id for h in same.hits] == [h.chunk_id for h in plain.hits]


def test_xbrl_facts_are_linked_to_corpus_filings(db, migrated, tmp_path):
    import gzip
    import json as _json

    from app.ingest.xbrl import load_facts

    concept = {"cik": 99, "taxonomy": "us-gaap", "tag": "Revenues", "units": {"USD": [
        {"start": "2022-01-01", "end": "2022-12-31", "val": 12500000000, "accn": "0000000099-23-000001", "fy": 2022, "fp": "FY"},
        {"start": "2022-01-01", "end": "2022-12-31", "val": 12500000000, "accn": "0000000099-23-000001", "frame": "CY2022"},
        {"start": "2021-01-01", "end": "2021-12-31", "val": 11600000000, "accn": "0000000099-23-000001"},
        {"start": "2019-01-01", "end": "2019-12-31", "val": 9000000000, "accn": "0000000099-20-000007"}]}}
    with gzip.open(tmp_path / "ACME_Revenues.json.gz", "wt", encoding="utf-8") as f:
        _json.dump(concept, f)
    (tmp_path / "ACME_Assets.json").write_text(_json.dumps({"cik": 99, "taxonomy": "us-gaap", "tag": "Assets", "units": {
        "USD": [{"end": "2022-12-31", "val": 30000000000, "accn": "0000000099-23-000001"}]}}), encoding="utf-8")
    manifest = {"documents": [{"doc_key": "ACME_2022_10K", "ticker": "ACME", "cik": 99, "accession": "0000000099-23-000001"}]}
    stats = load_facts(db, tmp_path, manifest)
    assert stats["facts_loaded"] == 3 and stats["values_outside_corpus"] == 1 and stats["documents_with_facts"] == 1
    assert load_facts(db, tmp_path, manifest)["facts_loaded"] == 3              # reload replaces, does not add
    rows = db.query("SELECT f.concept, f.period_start::text AS s, f.period_end::text AS e, f.value::text AS v, d.doc_key "
                    "FROM financial_facts f JOIN documents d ON d.id = f.document_id ORDER BY f.concept, f.period_end")
    assert [(r["concept"], r["s"], r["e"], r["v"]) for r in rows] == [
        ("Assets", None, "2022-12-31", "30000000000"), ("Revenues", "2021-01-01", "2021-12-31", "11600000000"),
        ("Revenues", "2022-01-01", "2022-12-31", "12500000000")]
    assert {r["doc_key"] for r in rows} == {"ACME_2022_10K"}


def test_sentence_window_search(db, migrated):
    """Kept last: it rewrites one chunk's text and puts it back."""
    if not _has_vector(db):
        pytest.skip("pgvector is not available on this server")
    from app.retrieval.vector import embed_windows

    emb = HashingEmbedder()
    row = db.query("SELECT c.id, c.text FROM chunks c JOIN documents d ON d.id = c.document_id "
                   "WHERE d.doc_key = 'ACME_2022_10K' AND c.chunk_type = 'text' ORDER BY c.id LIMIT 1")[0]
    filler = [f"Unrelated remark number {w} about {w}berries and {w}stone quarries in the valley." for w in
              ("alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel")]
    long_text = " ".join(filler[:4] + ["Card member retention remained high."] + filler[4:])
    try:
        db.execute("UPDATE chunks SET text = %(t)s::text, embedding = NULL WHERE id = %(id)s::bigint",
                   {"t": long_text, "id": row["id"]})
        embed_missing(db, emb)
        stats = embed_windows(db, emb)
        assert stats["windows"] >= 4 and stats["computed"] == stats["windows"]
        assert embed_windows(db, emb)["windows"] == 0                      # nothing left to do
        q = emb.embed_query("card member retention remained high")
        scope = QueryFilters(doc_keys=["ACME_2022_10K"])
        plain = {h.chunk_id: h.score for h in vector_search(db, q, k=50, filters=scope)}
        fine = vector_search(db, q, k=50, filters=scope, windows=True)
        assert fine[0].chunk_id == row["id"] and fine[0].score > plain[row["id"]] + 0.05
        assert {h.doc_key for h in fine} == {"ACME_2022_10K"} and len(fine) == len(plain)
        res = search(db, "Was Acme's card member retention high?",
                     SearchConfig("hybrid", ranker="bm25", scope="report", dense="window", k=3), load_companies(db), emb)
        assert row["id"] in [h.chunk_id for h in res.hits]
    finally:
        db.execute("DELETE FROM chunk_windows")
        db.execute("UPDATE chunks SET text = %(t)s::text, embedding = NULL WHERE id = %(id)s::bigint",
                   {"t": row["text"], "id": row["id"]})
        embed_missing(db, emb)


# ------------------------------------------------------------------ agent orchestration (V3)
from app.orchestration import agent  # noqa: E402

AGENT_Q = "By how much did Acme's revenue grow from 2021 to 2022?"
AGENT_CFG = PipelineConfig(search=SearchConfig("keyword", ranker="bm25", scope="report"), prompt_version="v0.5", cache_context=True)
SEARCH = {"status": "search", "answer": "", "claims": [],
          "searches": [{"company": "ACME", "fiscal_year": 2022, "form": "10-K", "query": "revenue"}]}


def _table_id(db):
    return str(db.query("SELECT id FROM chunks WHERE chunk_type = 'table'")[0]["id"])


def _agent_calc(table):
    return {"status": "calculate", "answer": "", "claims": [],
            "calculations": [{"id": "c1", "label": "revenue growth", "expression": "(current - prior) / prior", "unit": "percent",
                              "inputs": [{"name": "current", "value": "12,500", "unit": "USD millions", "chunk_id": table},
                                         {"name": "prior", "value": "11,600", "unit": "USD millions", "chunk_id": table}]}]}


def _agent_answer(table, text="Acme's revenue grew 7.76% from 2021 to 2022."):
    return {"status": "answered", "answer": text, "calculations": [], "abstain_reason": None,
            "claims": [{"text": text, "citations": [table], "quote": "| Revenue | $12,500 | $11,600 |"}]}


def _agent_run(db, replies, driver="loop", question=AGENT_Q):
    llm = ScriptedClient([r if isinstance(r, str) else json.dumps(r) for r in replies])
    return agent.run_agent(db, llm, question, AGENT_CFG, load_companies(db), driver=driver), llm


def test_search_then_calculate_then_answer(db, migrated):
    table = _table_id(db)
    res, llm = _agent_run(db, [SEARCH, _agent_calc(table), _agent_answer(table)])
    assert res.status == "answered" and "7.76%" in res.answer and not res.issues, res.issues
    assert res.model_calls == 3 and res.filters["orchestration"] == "agent" and res.filters["driver"] == "loop"
    assert res.filters["searches"][0]["docs"] == ["ACME_2022_10K"] and res.calculations[0]["display"] == "7.76%"
    first, second, third = (c[1] for c in llm.calls)
    assert "Filings available:" in first and "ACME" in first and "<chunk id=" not in first        # no excerpts up front
    assert "<chunk id=" in second and "Steps left: 5." in second
    assert "Computed results" in third and "c1, revenue growth = 7.76%" in third
    # each step extends the previous message, so the earlier parts are reusable prefixes
    assert llm.parts[1][:1] == llm.parts[0] and llm.parts[2][:2] == llm.parts[1]
    assert "search" in agent.SYSTEM and "HOW YOU WORK HERE" in agent.SYSTEM


def test_the_same_validator_applies(db, migrated):
    table = _table_id(db)
    res, _ = _agent_run(db, [SEARCH, _agent_calc(table), _agent_answer(table, "Acme's revenue grew 9.5% from 2021 to 2022.")])
    assert "9.5" not in res.answer and "NUMBER_UNSUPPORTED" in {i["code"] for i in res.issues}
    # a chunk the agent was never shown cannot be cited
    res, _ = _agent_run(db, [_agent_answer(table)])
    assert res.status != "answered"


def test_step_limit_and_abstention(db, migrated):
    res, llm = _agent_run(db, [SEARCH] * agent.MAX_STEPS)
    assert res.status == "abstained" and res.issues[0]["code"] == "STEP_LIMIT" and res.model_calls == agent.MAX_STEPS
    assert "This is your last step" in llm.calls[-1][1]
    assert res.filters["searches"][1]["new_chunks"] == [] and res.filters["searches"][1]["repeated_chunks"] > 0
    res, _ = _agent_run(db, [{"status": "abstained", "answer": "", "claims": [], "abstain_reason": "Globex is not among the filings"}],
                  question="Compare Acme's 2022 revenue with Globex's.")
    assert res.status == "abstained" and res.model_calls == 1 and "Globex" in res.abstain_reason


def test_a_filing_that_does_not_exist_is_reported_to_the_model(db, migrated):
    table = _table_id(db)
    missing = {"status": "search", "searches": [{"company": "ACME", "fiscal_year": 2015, "form": "10-K", "query": "revenue"}]}
    res, llm = _agent_run(db, [missing, SEARCH, _agent_calc(table), _agent_answer(table)])
    assert "no such filing" in llm.calls[1][1] and res.status == "answered" and res.model_calls == 4


def test_langgraph_drives_the_same_nodes(db, migrated):
    pytest.importorskip("langgraph")
    table = _table_id(db)
    res, llm = _agent_run(db, [SEARCH, _agent_calc(table), _agent_answer(table)], driver="langgraph")
    assert res.status == "answered" and "7.76%" in res.answer and res.model_calls == 3
    assert res.filters["driver"] == "langgraph"
    res, _ = _agent_run(db, [SEARCH] * agent.MAX_STEPS, driver="langgraph")
    assert res.status == "abstained" and res.issues[0]["code"] == "STEP_LIMIT"
