"""The question service against a real PostgreSQL: answers are stored with their citations, served
from the cache only while the corpus is the same, and a failed model call leaves no half answer."""

import json

import pytest

from app.llm.client import LLMError, ScriptedClient
from app.llm.stub import ExtractiveStub
from app.orchestration.fixed_pipeline import PipelineConfig
from app.retrieval.search import SearchConfig
from app.service import questions, tasks, uploads
from app.service.log import bind
from app.service.questions import QuestionRejected, Runtime
from tests.pg import db, needs_db, schema  # noqa: F401  (fixtures)

META = {"company": "Acme Corp", "ticker": "ACME", "form_type": "10-K", "fiscal_year": 2022, "report_date": "2022-12-31"}
CFG = PipelineConfig(search=SearchConfig("keyword", ranker="bm25", scope="report"), prompt_version="v0.5")
Q = "How many states does Acme sell rocket skates in, according to its 2022 10-K?"


def _filing(states: str) -> bytes:
    return (f"<html><body><p>Item 1. Business</p><p>Acme sells anvils and rocket skates to coyotes in {states} states "
            "through a network of desert outlets.</p><p>Item 1A. Risk Factors</p><p>Demand for anvils depends on the "
            "roadrunner population, which management cannot predict or control.</p></body></html>").encode()


def _runtime(llm, **kw) -> Runtime:
    return Runtime(llm=llm, config_name="test-fixed", config=CFG, **kw)


@pytest.mark.parametrize("bad, code", [("", "empty_question"), ("   ", "empty_question"), (None, "empty_question"),
                                       (12, "empty_question"), ("x" * 1001, "question_too_long")])
def test_question_checks(bad, code):
    with pytest.raises(QuestionRejected) as err:
        questions.check_question(bad)
    assert err.value.code == code
    assert questions.check_question("  What   was\nrevenue? ") == "What was revenue?"


def test_stub_answers_from_the_excerpts_or_abstains():
    stub = ExtractiveStub()
    prompt = ('<chunk id="7" company="Acme" type="table">\n| Revenue | 12,500 |\n</chunk>\n\n'
              '<chunk id="9" company="Acme" type="text">\nAcme sells anvils and rocket skates to coyotes in forty states.\n</chunk>'
              "\n\nQuestion: Where does Acme sell rocket skates?")
    reply = json.loads(stub.complete("system", prompt).text)
    assert reply["status"] == "answered" and reply["claims"][0]["citations"] == ["9"]
    assert reply["claims"][0]["quote"] == "Acme sells anvils and rocket skates to coyotes in forty states."
    assert json.loads(stub.complete("system", "\n\nQuestion: anything?").text)["status"] == "abstained"
    with pytest.raises(LLMError) as err:
        ExtractiveStub(fail="rate_limit").complete("s", prompt)
    assert err.value.kind == "rate_limit"


@needs_db
def test_answer_is_stored_cached_and_goes_stale_with_a_new_version(db, tmp_path):
    sub = uploads.submit(db, content=_filing("forty"), filename="acme.html", meta=META, upload_dir=tmp_path)
    assert tasks.work(db, worker="w", poll_seconds=0, max_jobs=3) == 1
    stub = ExtractiveStub()
    rt = _runtime(stub)
    with bind(request_id="req-1"):
        first = questions.ask(db, rt, Q)
    assert first.status == "answered" and not first.cached and first.http_status == 200
    assert "forty states" in first.body["answer"] and first.body["claims"][0]["citations"]
    row = db.query("SELECT status, request_id, cache_key, corpus_version, model_config_id FROM answers WHERE id = %(id)s::bigint",
                   {"id": first.answer_id})[0]
    assert row["status"] == "answered" and row["request_id"] == "req-1" and row["model_config_id"] is not None
    cites = db.query("SELECT chunk_id, verified FROM citations WHERE answer_id = %(id)s::bigint", {"id": first.answer_id})
    assert len(cites) == 1 and cites[0]["verified"] is True
    first_chunk = cites[0]["chunk_id"]

    # the same question again: no model call, a row of its own that points at the first
    second = questions.ask(db, rt, "  " + Q.upper().replace("ROCKET", "rocket") + " ")
    assert second.cached and second.body["answer"] == first.body["answer"] and stub.calls == 1
    assert db.query("SELECT served_from FROM answers WHERE id = %(id)s::bigint", {"id": second.answer_id})[0]["served_from"] == first.answer_id
    assert questions.get_answer(db, second.answer_id)["cached"] is True
    assert questions.get_answer(db, 10 ** 9) is None
    # caching can be switched off (load tests)
    assert not questions.ask(db, _runtime(stub, use_cache=False), Q).cached and stub.calls == 2

    # a new version of the same report: the cached answer must not be served, and the citation
    # must point into the new version (plan A7, the cache expiry test)
    new = uploads.submit(db, content=_filing("forty-eight"), filename="acme-v2.html", meta=META, upload_dir=tmp_path)
    assert new.created and new.job.id != sub.job.id
    assert tasks.work(db, worker="w", poll_seconds=0, max_jobs=3) == 1
    doc = db.query("SELECT id, version FROM documents WHERE doc_key = 'ACME_2022_10K'")
    assert len(doc) == 1 and doc[0]["version"] == 2
    third = questions.ask(db, rt, Q)
    assert not third.cached and "forty-eight states" in third.body["answer"] and stub.calls == 3
    new_chunk = db.query("SELECT chunk_id FROM citations WHERE answer_id = %(id)s::bigint", {"id": third.answer_id})[0]["chunk_id"]
    assert new_chunk != first_chunk
    assert db.query("SELECT count(*) AS n FROM chunks WHERE id = %(id)s::bigint", {"id": first_chunk})[0]["n"] == 0
    assert "forty-eight" in db.query("SELECT text FROM chunks WHERE id = %(id)s::bigint", {"id": new_chunk})[0]["text"]


@needs_db
@pytest.mark.parametrize("failure, code, http", [
    (LLMError("timeout", "no reply after 4 attempts", 4), "model_timeout", 504),
    (LLMError("rate_limit", "HTTP 429 after 4 attempts", 4), "model_rate_limited", 503),
    (LLMError("server", "HTTP 500 after 4 attempts", 4), "model_unavailable", 502),
    ("Sure! Here is what I found: revenue was", "output_not_json", 502),
])
def test_failed_model_call_leaves_no_half_answer(db, failure, code, http):
    replies = [failure, failure] if isinstance(failure, str) else [failure]
    served = questions.ask(db, _runtime(ScriptedClient(replies, model="m-" + code)), Q)
    assert served.status == "failed" and served.http_status == http
    assert served.body["error"]["code"] == code
    assert set(served.body) == {"id", "question", "status", "cached", "error"}          # no answer, no claims
    row = db.query("SELECT status, error, answer_json FROM answers WHERE id = %(id)s::bigint", {"id": served.answer_id})[0]
    stored = json.loads(row["answer_json"]) if isinstance(row["answer_json"], str) else row["answer_json"]
    assert row["status"] == "failed" and row["error"] == code and "answer" not in stored and "claims" not in stored
    assert db.query("SELECT count(*) AS n FROM citations WHERE answer_id = %(id)s::bigint", {"id": served.answer_id})[0]["n"] == 0
    # a failure is never served from the cache: the same question to the same model is asked again
    working = ExtractiveStub()
    working.model = "m-" + code
    again = questions.ask(db, _runtime(working), Q)
    assert again.status == "answered" and not again.cached and working.calls == 1


@needs_db
def test_no_answered_row_without_validation(db):
    rows = db.query("SELECT answer_json FROM answers WHERE status = 'answered' AND served_from IS NULL")
    assert rows
    for r in rows:
        payload = json.loads(r["answer_json"]) if isinstance(r["answer_json"], str) else r["answer_json"]
        assert payload["validated"] is True and payload["claims"]
