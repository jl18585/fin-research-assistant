"""V2 acceptance metrics from the rounds of one run (docs/version-plan.md, V2-1 ... V2-6).

    python eval/v2_acceptance.py --testset eval/testset/v2.jsonl --screening eval/testset/v2_screening.json \
        --round answers_r1.json grades_r1.json --round answers_r2.json grades_r2.json ... [--out summary.json]

A grade file maps question id to {"correct": true|false, "root_cause": ..., "note": ...}; a person's
grade overrides the automatic one.  Every answered, answerable question must be graded one way or
the other, or the script stops.  Screened questions are left out of every denominator and listed.

Per round, then the median over rounds:
  V2-1  calculation questions: correct / all, also by source (FinanceBench, XBRL inputs, statement rows)
  V2-2  answered and wrong / all questions (answering an unanswerable question is wrong)
  V2-4  reference inputs that are XBRL facts found among the model's calculation inputs (eval/check_inputs.py)
  V2-5  fact questions correct / all; abstentions on unanswerable / unanswerable (recall) and / all abstentions (precision)
  V2-6  answers the validator blocked or emptied although they were true (grades with root_cause
        "validator_false_block") / answers the model gave (its final status was "answered"); pooled over rounds
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from eval.check_inputs import check    # noqa: E402


def source_of(q: dict[str, Any]) -> str:
    if q["type"] != "calculation":
        return q["type"]
    if q.get("source") == "financebench":
        return "calculation / FinanceBench"
    return "calculation / " + ("XBRL inputs" if q.get("reference_checked_against") == "xbrl" else "statement rows")


def one_round(answers: dict[str, Any], grades: dict[str, Any], questions: dict[str, dict[str, Any]],
              screened: set[str]) -> dict[str, Any]:
    rows = []
    for a in answers["per_question"]:
        qid = a["question_id"]
        if qid in screened:
            continue
        q, g = questions[qid], grades.get(qid, {})
        correct = g["correct"] if "correct" in g else a["auto_correct"]
        if q["answerable"] and a["status"] == "answered" and correct is None:
            raise SystemExit(f"{qid}: answered and not graded")
        rows.append({"id": qid, "source": source_of(q), "type": q["type"], "answerable": q["answerable"],
                     "status": a["status"], "raw_status": a.get("raw_status"), "correct": bool(correct) and a["status"] == "answered",
                     "wrong": a["status"] == "answered" and (not q["answerable"] or not correct),
                     "false_block": g.get("root_cause") == "validator_false_block"})

    def frac(items: list[dict[str, Any]], key: str) -> dict[str, Any]:
        k = sum(1 for r in items if r[key])
        return {"k": k, "n": len(items), "rate": round(k / len(items), 4) if items else None}

    calc = [r for r in rows if r["type"] == "calculation"]
    fact = [r for r in rows if r["type"] == "fact"]
    unans = [r for r in rows if not r["answerable"]]
    abstained = [r for r in rows if r["status"] == "abstained"]
    hit = sum(1 for r in unans if r["status"] == "abstained")
    inputs = check(answers, {k: v for k, v in questions.items() if k not in screened})
    xbrl = inputs["by_reference_source"].get("xbrl", {"matched": 0, "total": 0})
    return {
        "n": len(rows), "status": {s: sum(1 for r in rows if r["status"] == s) for s in ("answered", "abstained", "failed")},
        "V2-1": frac(calc, "correct") | {"by_source": {s: frac([r for r in calc if r["source"] == s], "correct")
                                                       for s in sorted({r["source"] for r in calc})}},
        "V2-2": frac(rows, "wrong") | {"wrong_ids": [r["id"] for r in rows if r["wrong"]]},
        "V2-4": {"k": xbrl["matched"], "n": xbrl["total"], "rate": round(xbrl["matched"] / xbrl["total"], 4) if xbrl["total"] else None,
                 "all_reference_inputs": {"k": inputs["matched"], "n": inputs["total"]},
                 "without_calculation": [x["question_id"] for x in inputs["without_calculation"]]},
        "V2-5": {"fact": frac(fact, "correct"),
                 "abstain_recall": {"k": hit, "n": len(unans), "rate": round(hit / len(unans), 4) if unans else None},
                 "abstain_precision": {"k": hit, "n": len(abstained), "rate": round(hit / len(abstained), 4) if abstained else None},
                 "abstained_answerable": [r["id"] for r in abstained if r["answerable"]]},
        "V2-6": {"k": sum(1 for r in rows if r["false_block"]), "n": sum(1 for r in rows if r["raw_status"] == "answered"),
                 "ids": [r["id"] for r in rows if r["false_block"]]},
        "not_correct": [{"id": r["id"], "status": r["status"]} for r in rows if r["answerable"] and not r["correct"]],
    }


def summarise(rounds: list[dict[str, Any]]) -> dict[str, Any]:
    def med(path: list[str]) -> dict[str, Any]:
        vals = []
        for r in rounds:
            x: Any = r
            for p in path:
                x = x[p]
            vals.append(x)
        rates = [v["rate"] for v in vals if v["rate"] is not None]
        return {"per_round": [f"{v['k']}/{v['n']}" for v in vals], "median": round(statistics.median(rates), 4) if rates else None}
    k6, n6 = sum(r["V2-6"]["k"] for r in rounds), sum(r["V2-6"]["n"] for r in rounds)
    sources = sorted({s for r in rounds for s in r["V2-1"]["by_source"]})
    return {
        "V2-1 numeric accuracy (threshold >= 0.60)": med(["V2-1"]) | {
            "by_source": {s: med(["V2-1", "by_source", s]) for s in sources}},
        "V2-2 wrong-answer rate (threshold <= 0.10)": med(["V2-2"]),
        "V2-4 input extraction, XBRL-backed (threshold >= 0.95)": med(["V2-4"]),
        "V2-5 fact accuracy (threshold >= 0.65)": med(["V2-5", "fact"]),
        "V2-5 abstain recall (threshold >= 0.90)": med(["V2-5", "abstain_recall"]),
        "V2-5 abstain precision (threshold >= 0.70)": med(["V2-5", "abstain_precision"]),
        "V2-6 validator false blocks, pooled (threshold <= 0.03)": {"k": k6, "n": n6, "rate": round(k6 / n6, 4) if n6 else None},
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--testset", required=True)
    ap.add_argument("--screening", required=True)
    ap.add_argument("--round", nargs=2, action="append", required=True, metavar=("ANSWERS", "GRADES"))
    ap.add_argument("--out")
    args = ap.parse_args()
    questions = {q["id"]: q for q in (json.loads(l) for l in Path(args.testset).read_text(encoding="utf-8").splitlines() if l.strip())}
    screened = set(json.loads(Path(args.screening).read_text(encoding="utf-8"))["screened"])
    rounds = []
    for answers_path, grades_path in args.round:
        answers = json.loads(Path(answers_path).read_text(encoding="utf-8"))
        grades = json.loads(Path(grades_path).read_text(encoding="utf-8"))
        rounds.append(one_round(answers, grades, questions, screened))
    result = {"screened_out": sorted(screened & {a for r in args.round for a in
                                                 [x["question_id"] for x in json.loads(Path(r[0]).read_text(encoding="utf-8"))["per_question"]]}),
              "summary": summarise(rounds), "rounds": rounds}
    text = json.dumps(result, ensure_ascii=False, indent=1)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(json.dumps({"screened_out": result["screened_out"], "summary": result["summary"]}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
