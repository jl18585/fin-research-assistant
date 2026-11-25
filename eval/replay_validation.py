"""Re-run parsing and validation on the model replies saved by a finished run,
without calling the model again.

    python eval/replay_validation.py --answers answers_v0_<config>.json

Use it to see what a change in output handling or in the validator does to an
existing run: the model's words are fixed, only our processing changes.  The
database must hold the same chunks (same ids) as the run did.  A replay is not
a new run and must be reported as a replay.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.db.client import connect                                              # noqa: E402
from app.orchestration.fixed_pipeline import _normalise, parse_model_json       # noqa: E402
from app.retrieval.filters import parse_query                                   # noqa: E402
from app.retrieval.keyword import load_companies                                # noqa: E402
from app.validation.abstain import Requested                                    # noqa: E402
from app.validation.schema import ChunkRecord                                   # noqa: E402
from app.validation.validator import validate_answer                            # noqa: E402


def replay(answers: dict[str, Any], named_scope: bool = False) -> list[dict[str, Any]]:
    db = connect()
    companies = load_companies(db)
    rows = db.query("SELECT c.id, c.text, c.chunk_type, d.ticker, d.company, d.fiscal_year, d.fiscal_period, "
                    "d.form_type, d.report_date::text AS report_date FROM chunks c JOIN documents d ON d.id = c.document_id")
    records = {str(r["id"]): ChunkRecord(chunk_id=str(r["id"]), text=r["text"], chunk_type=r["chunk_type"],
                                         ticker=r["ticker"], company=r["company"], fiscal_year=r["fiscal_year"],
                                         fiscal_period=r["fiscal_period"], form_type=r["form_type"],
                                         report_date=r["report_date"]) for r in rows}
    out = []
    for q in answers["per_question"]:
        raw = q.get("raw_model_output")
        if not raw:
            out.append({"question_id": q["question_id"], "was": q["status"], "now": q["status"], "changed": False,
                        "answer": q["answer"], "issues": []})
            continue
        # the model may only cite what it was shown; older result files did not record that list
        shown = {str(r["chunk_id"]) for r in q.get("retrieved", [])} or set(records)
        missing = shown - set(records)
        if missing:
            raise SystemExit(f"{q['question_id']}: chunks {sorted(missing)[:5]} are not in this database")
        parsed = parse_model_json(raw)
        if parsed is None:
            out.append({"question_id": q["question_id"], "was": q["status"], "now": "failed", "changed": q["status"] != "failed",
                        "answer": "", "issues": ["OUTPUT_NOT_JSON"]})
            continue
        # a run with the calculation step: the program's results and the plan's figure claims were attached
        # to the model's final reply before validation (fixed_pipeline.assemble); do the same here
        final = dict(parsed)
        computed = q.get("calculations") or []
        if computed:
            plan = parse_model_json(q.get("raw_calc_plan") or "") or {}
            own = [c for c in (final.get("claims") or []) if isinstance(c, dict)]
            texts = {str(c.get("text", "")).strip() for c in own}
            final["claims"] = own + [c for c in (plan.get("claims") or [])
                                     if isinstance(c, dict) and str(c.get("text", "")).strip() not in texts]
        final = _normalise(final)
        final["calculations"] = [{"expression": c["expression"], "inputs": c["inputs"], "params": c.get("params") or {},
                                  "result": c["value"], "unit": c.get("unit") or None, "label": c.get("label"),
                                  "display": c.get("display")} for c in computed]
        f = parse_query(q["question"], companies)
        v = validate_answer(final, lambda cid: records.get(cid) if cid in shown else None,
                            question=q["question"],
                            requested=None if named_scope else Requested(tuple(f.tickers), tuple(f.fiscal_years)),
                            retrieved=[records[c] for c in shown])
        out.append({"question_id": q["question_id"], "was": q["status"], "now": v.status,
                    "changed": v.status != q["status"], "answer": v.answer, "issues": [i.code for i in v.issues]})
    db.close()
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--answers", required=True)
    ap.add_argument("--named-scope", action="store_true",
                    help="the run named each question's filings (scope_docs): no company / period coverage check")
    args = ap.parse_args()
    rows = replay(json.loads(Path(args.answers).read_text(encoding="utf-8")), named_scope=args.named_scope)
    for r in rows:
        if r["changed"]:
            print(f"{r['question_id']}: {r['was']} -> {r['now']}  {r['issues']}  {r['answer'][:110]!r}")
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["now"]] = counts.get(r["now"], 0) + 1
    print(f"changed {sum(r['changed'] for r in rows)} of {len(rows)}; status now: {counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
