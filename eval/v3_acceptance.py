"""V3 metrics from the rounds of one run, per orchestration (docs/version-plan.md, V3-1 ... V3-3).

    python eval/v3_acceptance.py --testset eval/testset/v3.jsonl \
        --pipeline fixed  answers_fixed_r1.json grades_fixed_r1.json  [answers_r2 grades_r2 ...] \
        --pipeline agent  answers_agent_r1.json grades_agent_r1.json  [...]   [--out summary.json]

A grade file maps question id to {"correct": true|false, "root_cause": ..., "note": ...}.  For a
multi-document question the automatic check only establishes that every key value of the reference
is stated; the order or direction the question asks for is read by a person, so every answered
multi-document question must have a grade, or the script stops.

Per round and pipeline:
  V3-1  multi-document questions correct / all
  V3-2  answered and wrong / all questions (answering an unanswerable question is wrong)
  and for V3-3: model calls, tokens, cost and latency per question.
Then the median over rounds, and the spread (min, max) that shows run-to-run variation.
"""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path
from typing import Any


def one_round(answers: dict[str, Any], grades: dict[str, Any], questions: dict[str, dict[str, Any]]) -> dict[str, Any]:
    rows = []
    for a in answers["per_question"]:
        q, g = questions[a["question_id"]], grades.get(a["question_id"], {})
        if q["answerable"] and a["status"] == "answered" and "correct" not in g:
            raise SystemExit(f"{a['question_id']}: answered and not graded")
        correct = bool(g.get("correct")) and a["status"] == "answered"
        rows.append({"id": a["question_id"], "kind": q.get("kind", q["type"]), "answerable": q["answerable"],
                     "status": a["status"], "correct": correct,
                     "wrong": a["status"] == "answered" and (not q["answerable"] or not correct),
                     "calls": a.get("model_calls") or 0, "cost": a.get("cost_usd") or 0.0,
                     "tokens_in": a.get("tokens_in") or 0, "latency": (a.get("latency_ms") or {}).get("total") or 0,
                     "root_cause": g.get("root_cause")})
    multi = [r for r in rows if r["answerable"]]
    unans = [r for r in rows if not r["answerable"]]

    def frac(k: int, n: int) -> dict[str, Any]:
        return {"k": k, "n": n, "rate": round(k / n, 4) if n else None}
    return {
        "n": len(rows),
        "status": {s: sum(1 for r in rows if r["status"] == s) for s in ("answered", "abstained", "failed")},
        "V3-1": frac(sum(1 for r in multi if r["correct"]), len(multi)) | {
            "by_kind": {k: frac(sum(1 for r in multi if r["kind"] == k and r["correct"]), sum(1 for r in multi if r["kind"] == k))
                        for k in sorted({r["kind"] for r in multi})}},
        "V3-2": frac(sum(1 for r in rows if r["wrong"]), len(rows)) | {"wrong_ids": [r["id"] for r in rows if r["wrong"]]},
        "abstained_unanswerable": frac(sum(1 for r in unans if r["status"] == "abstained"), len(unans)),
        "abstained_answerable": [r["id"] for r in multi if r["status"] == "abstained"],
        "failed": [r["id"] for r in rows if r["status"] == "failed"],
        "not_correct": [{"id": r["id"], "status": r["status"], "root_cause": r["root_cause"]} for r in multi if not r["correct"]],
        "cost_usd": round(sum(r["cost"] for r in rows), 6),
        "cost_per_question": round(sum(r["cost"] for r in rows) / len(rows), 6),
        "calls_per_question": round(sum(r["calls"] for r in rows) / len(rows), 2),
        "tokens_in_per_question": round(sum(r["tokens_in"] for r in rows) / len(rows)),
        "median_latency_ms": int(statistics.median(r["latency"] for r in rows)),
    }


def summarise(rounds: list[dict[str, Any]]) -> dict[str, Any]:
    def stat(values: list[float]) -> dict[str, Any]:
        return {"per_round": values, "median": round(statistics.median(values), 4), "min": min(values), "max": max(values)}
    return {
        "V3-1 multi-document accuracy": stat([r["V3-1"]["rate"] for r in rounds]) | {"counts": [f"{r['V3-1']['k']}/{r['V3-1']['n']}" for r in rounds]},
        "V3-2 wrong-answer rate": stat([r["V3-2"]["rate"] for r in rounds]) | {"counts": [f"{r['V3-2']['k']}/{r['V3-2']['n']}" for r in rounds]},
        "unanswerable abstained": [f"{r['abstained_unanswerable']['k']}/{r['abstained_unanswerable']['n']}" for r in rounds],
        "cost per question (USD)": stat([r["cost_per_question"] for r in rounds]),
        "model calls per question": stat([r["calls_per_question"] for r in rounds]),
        "median latency (ms)": stat([r["median_latency_ms"] for r in rounds]),
        "total cost (USD)": round(sum(r["cost_usd"] for r in rounds), 6),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--testset", required=True)
    ap.add_argument("--pipeline", nargs="+", action="append", required=True, metavar="NAME_AND_FILES")
    ap.add_argument("--out")
    args = ap.parse_args()
    questions = {q["id"]: q for q in (json.loads(l) for l in Path(args.testset).read_text(encoding="utf-8").splitlines() if l.strip())}
    result: dict[str, Any] = {}
    for spec in args.pipeline:
        name, files = spec[0], spec[1:]
        if len(files) % 2:
            raise SystemExit(f"{name}: give answers and grades files in pairs")
        rounds = [one_round(json.loads(Path(files[i]).read_text(encoding="utf-8")),
                            json.loads(Path(files[i + 1]).read_text(encoding="utf-8")), questions)
                  for i in range(0, len(files), 2)]
        result[name] = {"summary": summarise(rounds), "rounds": rounds}
    if len(result) == 2:
        (a, ra), (b, rb) = result.items()
        result["difference"] = {
            f"{b} minus {a}": {key: round(rb["summary"][key]["median"] - ra["summary"][key]["median"], 6)
                               for key in ("V3-1 multi-document accuracy", "V3-2 wrong-answer rate", "cost per question (USD)",
                                           "model calls per question", "median latency (ms)")}}
    text = json.dumps(result, ensure_ascii=False, indent=1)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(json.dumps({k: (v["summary"] if "summary" in v else v) for k, v in result.items()}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
