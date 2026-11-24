"""Segment timing: exclusive times that add up, and every segment of plan A7 recorded for a question."""

import json
import time

from app import trace
from app.llm.client import ScriptedClient
from app.orchestration.fixed_pipeline import PipelineConfig
from app.retrieval.search import SearchConfig
from app.service import questions, tasks, uploads
from app.service.questions import Runtime
from tests.pg import db, needs_db, schema  # noqa: F401  (fixtures)


def test_spans_are_exclusive_and_counted():
    with trace.collect() as spans:
        with trace.span("retrieve"):
            time.sleep(0.02)
            with trace.span("parse"):
                time.sleep(0.03)
            with trace.span("model"):
                time.sleep(0.01)
        with trace.span("model"):
            time.sleep(0.01)
    out = trace.rounded(spans)
    assert out["calls"] == {"parse": 1, "model": 2, "retrieve": 1}
    assert 25 <= out["ms"]["parse"] < 60 and 15 <= out["ms"]["retrieve"] < 30 and 15 <= out["ms"]["model"] < 45
    with trace.span("model"):                       # outside collect(): nothing is recorded, nothing breaks
        pass
    assert spans == {k: v for k, v in spans.items()}


@needs_db
def test_all_six_segments_are_recorded_for_a_question(db, tmp_path):
    html = (b"<html><body><p>Item 8. Financial Statements</p><p>Acme Corp reported revenue of 12,500 for 2022 and 11,600 "
            b"for 2021 in its consolidated statements of income for the year.</p></body></html>")
    uploads.submit(db, content=html, filename="a.html", upload_dir=tmp_path,
                   meta={"company": "Acme Corp", "ticker": "ACME", "form_type": "10-K", "fiscal_year": 2022})
    assert tasks.work(db, worker="w", poll_seconds=0, max_jobs=2) == 1
    chunk = db.query("SELECT id FROM chunks WHERE text LIKE '%%12,500%%' ORDER BY id LIMIT 1")[0]["id"]
    quote = "Acme Corp reported revenue of 12,500 for 2022 and 11,600 for 2021"
    plan = {"status": "calculate", "calculations": [{
        "id": "c1", "label": "revenue growth", "expression": "(a - b) / b", "unit": "percent",
        "inputs": [{"name": "a", "value": "12,500", "unit": "USD", "chunk_id": str(chunk)},
                   {"name": "b", "value": "11,600", "unit": "USD", "chunk_id": str(chunk)}]}]}
    answer = {"status": "answered", "answer": "Acme's revenue grew 7.76% in 2022.", "calculations": [], "abstain_reason": None,
              "claims": [{"text": "Revenue was 12,500 in 2022 and 11,600 in 2021.", "citations": [str(chunk)], "quote": quote}]}
    cfg = PipelineConfig(search=SearchConfig("keyword", ranker="bm25", scope="report", rerank="overlap"), prompt_version="v0.5")
    rt = Runtime(llm=ScriptedClient([json.dumps(plan), json.dumps(answer)]), config_name="trace-test", config=cfg, use_cache=False)
    served = questions.ask(db, rt, "By how much did Acme's revenue grow in 2022?")
    assert served.status == "answered", served.body
    stored = db.query("SELECT answer_json FROM answers WHERE id = %(id)s::bigint", {"id": served.answer_id})[0]["answer_json"]
    timing = (json.loads(stored) if isinstance(stored, str) else stored)["timing"]
    assert set(timing["ms"]) == set(trace.SEGMENTS), timing
    assert timing["calls"]["model"] == 2 and timing["calls"]["tool"] == 1 and timing["calls"]["validate"] >= 1
    assert sum(timing["ms"].values()) <= timing["total_ms"] + 1
    assert set(trace.SEGMENTS) <= set(served.timing) and served.timing["total"] >= 0
