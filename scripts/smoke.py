"""Smoke check of a fresh deployment (`docker compose up`): empty database -> migrations
-> ingest one small filing -> embeddings and sentence windows -> keyword, vector and
hybrid search -> validated answer from a scripted model.  No network, no model key.

Exits non-zero on the first thing that does not work.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.db.client import connect                                          # noqa: E402
from app.db.migrate import migrate                                         # noqa: E402
from app.ingest.pipeline import DocMeta, ingest_document                   # noqa: E402
from app.llm.client import ScriptedClient                                  # noqa: E402
from app.orchestration.fixed_pipeline import PipelineConfig, answer_question   # noqa: E402
from app.retrieval.embedder import HashingEmbedder                         # noqa: E402
from app.retrieval.keyword import load_companies                           # noqa: E402
from app.retrieval.search import SearchConfig, search                      # noqa: E402
from app.retrieval.vector import embed_missing, embed_windows              # noqa: E402

FILING = """<html><body>
<div>PART I</div><div>Item 1. Business</div>
<div>Smoke Test Corp makes anvils and rocket skates. Demand for anvils was steady during the year.
Rocket skates were introduced in the second quarter. The company employs 1,250 people in two plants.
Customer retention remained high throughout fiscal 2022.</div>
<div>PART II</div><div>Item 8. Financial Statements</div>
<div>CONSOLIDATED STATEMENTS OF INCOME</div><div>(In millions)</div>
<table><tr><td></td><td>2022</td><td>2021</td></tr>
<tr><td>Revenue</td><td>$1,250</td><td>$1,100</td></tr>
<tr><td>Net income</td><td>210</td><td>180</td></tr></table>
</body></html>"""


def wait_for_db(attempts: int = 30):
    for i in range(attempts):
        try:
            db = connect()
            db.query("SELECT 1 AS ok")
            return db
        except Exception as exc:                      # the database container may still be starting
            if i == attempts - 1:
                raise
            print(f"database not ready ({type(exc).__name__}); retrying", flush=True)
            time.sleep(2)
    raise RuntimeError("unreachable")


def main() -> int:
    db = wait_for_db()
    report = migrate(db)
    print("migrations:", json.dumps(report))
    vector = not report["skipped"]
    if not vector and os.environ.get("SMOKE_ALLOW_NO_VECTOR") != "1":
        raise AssertionError("a migration was skipped (is pgvector installed in the database image?)")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "SMOKE_2022_10K.html"
        path.write_text(FILING, encoding="utf-8")
        res = ingest_document(db, path, DocMeta(doc_key="SMOKE_2022_10K", company="Smoke Test Corp", ticker="SMOKE",
                                                form_type="10-K", fiscal_year=2022, fiscal_period="FY",
                                                report_date="2022-12-31", source_format="html"))
    print("ingest:", res.status, res.n_chunks, "chunks")
    assert res.status in ("ingested", "skipped_duplicate"), res          # a second `up` on the same volume is fine
    emb = HashingEmbedder()
    configs = [SearchConfig("keyword", ranker="bm25", scope="report")]
    if vector:
        print("embeddings:", embed_missing(db, emb), "windows:", embed_windows(db, emb))
        configs += [SearchConfig("vector", scope="report", dense="window"),
                    SearchConfig("hybrid", ranker="bm25", rrf_k=10, scope="report")]
    companies = load_companies(db)
    for cfg in configs:
        found = search(db, "What was Smoke Test Corp's revenue in FY2022?", cfg, companies, emb)
        print(f"search {cfg.mode}: {len(found.hits)} hits, filings {found.applied.doc_keys}")
        assert found.hits and found.applied.doc_keys == ["SMOKE_2022_10K"]
    table = next(h for h in found.hits if h.chunk_type == "table")
    reply = json.dumps({"status": "answered", "answer": "Revenue was $1,250 million in 2022.",
                        "claims": [{"text": "Revenue was $1,250 million in 2022.", "citations": [str(table.chunk_id)],
                                    "quote": "Revenue | $1,250 | $1,100"}], "calculations": []})
    out = answer_question(db, ScriptedClient([reply]), "What was Smoke Test Corp's revenue in FY2022?",
                          PipelineConfig(search=SearchConfig("keyword", ranker="bm25", scope="report")), companies)
    print("answer:", out.status, "|", out.answer, "| issues:", [i["code"] for i in out.issues])
    assert out.status == "answered" and not out.issues
    bad = json.dumps({"status": "answered", "answer": "Revenue was $9,999 million in 2022.",
                      "claims": [{"text": "Revenue was $9,999 million in 2022.", "citations": [str(table.chunk_id)],
                                  "quote": "Revenue | $1,250 | $1,100"}], "calculations": []})
    out = answer_question(db, ScriptedClient([bad, bad]), "What was Smoke Test Corp's revenue in FY2022?",
                          PipelineConfig(search=SearchConfig("keyword", ranker="bm25", scope="report")), companies)
    print("changed number:", out.status, [i["code"] for i in out.issues])
    assert out.status != "answered", "the validator let a changed number through"
    db.close()
    print("smoke check passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
